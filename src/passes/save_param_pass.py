"""
SaveParamPass — register SAVE and PARAMETER attributes in symtab.

Walks all units to find SAVE and PARAMETER declarations and
marks corresponding symbols in ctx.global_symbols.
"""

from __future__ import annotations

from src.passes.infrastructure import Pass, PassContext, PassResult


class SaveParamPass(Pass):
    """Register SAVE and PARAMETER attributes from declarations.

    Modifies ctx.global_symbols in-place.
    """

    name = "save-param"
    description = "Register SAVE and PARAMETER symbol attributes"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "parse_result"}
    produces: Set[str] = set()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                self._scan(unit, ctx)

        return PassResult.success(input_data)

    def _scan(self, unit: dict, ctx: PassContext):
        body = unit.get("body", [])
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") != "Declaration":
                continue
            vt = stmt.get("var_type", "")
            if vt == "SAVE":
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "").lower()
                    if vname and vname in ctx.global_symbols:
                        ctx.global_symbols[vname].is_save = True
            elif vt == "PARAMETER":
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "").lower()
                    if vname and vname in ctx.global_symbols:
                        ctx.global_symbols[vname].is_parameter = True

        for child in unit.get("contains", []):
            self._scan(child, ctx)
