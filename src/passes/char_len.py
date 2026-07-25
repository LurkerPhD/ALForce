"""
CharLenPass — Detect CHARACTER*(*) parameters for hidden length arguments.

Populates:
  - ``ctx.assumed_char_params`` — {func_name_lower: [param_index, ...]}
  - ``ctx.global_symbols[name].is_assumed_char = True``
  - ``HirParam.is_assumed_char = True`` on hir_units params
"""

from __future__ import annotations
from typing import Dict, List

from src.passes.infrastructure import Pass, PassContext, PassResult


class CharLenPass(Pass):
    """Detect CHARACTER*(*) parameters needing hidden length args."""

    name = "char-len"
    description = "Detect CHARACTER*(*) parameters needing hidden length args"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        result: Dict[str, List[int]] = {}

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                self._scan(unit, result)

        ctx.assumed_char_params = result

        # ── Write is_assumed_char onto HirSymbol and HirParam nodes ──
        gs = getattr(ctx, 'global_symbols', {})
        h_units = getattr(ctx, 'hir_units', []) or []
        for func_name, param_indexes in result.items():
            for hu in h_units:
                if hu.name.lower() != func_name:
                    continue
                for idx in param_indexes:
                    if idx < len(hu.params):
                        hu.params[idx].is_assumed_char = True
                        pname = hu.params[idx].name.lower()
                        if pname in gs:
                            gs[pname].is_assumed_char = True
                break

        return PassResult.success(input_data)

    def _scan(self, unit: dict, result: Dict[str, List[int]]):
        utype = unit.get("__type__", "")
        uname = unit.get("name", "").lower()
        if utype not in ("Subroutine", "Function"):
            return
        params = unit.get("params", [])
        if not params:
            return
        param_index = {}
        for pi, p in enumerate(params):
            pname = p.get("name", "") if isinstance(p, dict) else str(p)
            if pname:
                param_index[pname.lower()] = pi
        assumed_indexes = []
        for stmt in unit.get("body", []):
            if not (isinstance(stmt, dict) and stmt.get("__type__") == "Declaration"):
                continue
            if stmt.get("var_type") == "PARAMETER":
                continue
            for vi in stmt.get("variables", []):
                vname = vi.get("name", "").lower()
                char_len = vi.get("char_len", 0)
                if char_len == -1 and vname in param_index:
                    assumed_indexes.append(param_index[vname])
        if assumed_indexes:
            result[uname] = sorted(set(assumed_indexes))
        for child in unit.get("contains", []):
            self._scan(child, result)
