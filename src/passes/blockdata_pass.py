"""
BlockDataPass — extract BlockData DATA initialization information.

Populates ``ctx.blockdata_inits``: [{common_name, vars, inits}, ...]
"""

from __future__ import annotations
from typing import Dict, List, Any

from src.passes.infrastructure import Pass, PassContext, PassResult


class BlockDataPass(Pass):
    """Extract BlockData DATA initialization information."""

    name = "blockdata"
    description = "Extract BlockData DATA initialization info"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"parse_result"}
    produces: Set[str] = {"blockdata_inits"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        blockdata_inits = []

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                if unit.get("__type__") != "BlockData":
                    continue
                body = unit.get("body", [])
                common_name = ""
                common_vars = []
                data_inits = {}

                for stmt in body:
                    if not isinstance(stmt, dict):
                        continue
                    if stmt.get("__type__") == "Declaration" and stmt.get("var_type") == "COMMON":
                        common_name = stmt.get("common_name", "")
                        for vi in stmt.get("variables", []):
                            vname = vi.get("name", "").lower()
                            vtype = vi.get("type", "INTEGER")
                            vdims = vi.get("dimension", [])
                            vkind = vi.get("kind", 0)
                            if vkind:
                                kind_map = {"INTEGER": {1: "*1", 2: "*2", 4: "", 8: "*8"},
                                            "REAL": {4: "", 8: "*8", 16: "*16"}}
                                suffix = kind_map.get(vtype, {}).get(vkind, "")
                                vtype = f"{vtype}{suffix}" if suffix else vtype
                            common_vars.append((vname, vtype, vdims))
                    elif stmt.get("__type__") == "DataStmt":
                        self._collect_data(stmt, data_inits)

                if data_inits and common_name:
                    blockdata_inits.append({
                        "common_name": common_name,
                        "vars": common_vars,
                        "inits": data_inits,
                    })

        ctx.blockdata_inits = blockdata_inits
        return PassResult.success(input_data)

    @staticmethod
    def _collect_data(stmt: dict, data_map: Dict[str, str]):
        targets = stmt.get("targets", [])
        values = stmt.get("values", [])
        if len(targets) == 1 and len(values) > 1:
            t = targets[0]
            if isinstance(t, dict):
                tname = t.get("name", "").lower()
                all_vals = []
                for v in values:
                    if isinstance(v, dict):
                        lit = v.get("value", str(v))
                        all_vals.append(str(lit) if not isinstance(lit, (list, tuple)) else "0")
                if tname and all_vals:
                    data_map[tname] = "{" + ", ".join(all_vals) + "}"
        else:
            for t, v in zip(targets, values):
                if isinstance(t, dict) and isinstance(v, dict):
                    tname = t.get("name", "").lower()
                    lit = v.get("value", str(v))
                    if tname:
                        data_map[tname] = str(lit) if not isinstance(lit, (list, tuple)) else "0"
