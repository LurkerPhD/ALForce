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
        bare_save = False
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") != "Declaration":
                continue
            vt = stmt.get("var_type", "")
            attributes = stmt.get("attributes", [])
            if vt == "SAVE":
                vars_list = stmt.get("variables", [])
                if not vars_list:
                    # Bare SAVE: mark all eligible local variables
                    bare_save = True
                else:
                    for vi in vars_list:
                        vname = vi.get("name", "").lower()
                        if vname and vname in ctx.global_symbols:
                            ctx.global_symbols[vname].is_save = True
            if vt == "PARAMETER" or "PARAMETER" in [a.upper() for a in attributes]:
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "").lower()
                    if vname and vname in ctx.global_symbols:
                        ctx.global_symbols[vname].is_parameter = True

        if bare_save:
            # Mark all local variables (not PARAMETER, not COMMON, not
            # EXTERNAL, not function params) as SAVE'd.
            # Per Fortran standard, bare SAVE only applies to variables
            # local to the current unit scope — not global symbols from
            # other units.
            unit_name = unit.get("name", "").lower() if unit.get("name") else ""
            param_names = {hp.get("name", "").lower() for hp in unit.get("params", []) if hp.get("name")}
            result_name = unit.get("result_name", "").lower() if unit.get("result_name") else ""
            # Collect local variable names from declaration statements
            local_var_names = set()
            for stmt in body:
                if not isinstance(stmt, dict) or stmt.get("__type__") != "Declaration":
                    continue
                vt = stmt.get("var_type", "").upper()
                if vt in ("EXTERNAL", "PARAMETER", "COMMON", "IMPLICIT", "NAMELIST"):
                    continue
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "").lower()
                    if vname:
                        local_var_names.add(vname)
            # Exclude params and function result name
            local_var_names -= param_names
            local_var_names.discard(unit_name)
            local_var_names.discard(result_name)
            for vname in local_var_names:
                sym = ctx.global_symbols.get(vname)
                if sym is None:
                    continue
                if sym.is_parameter or sym.is_common or sym.is_external:
                    continue
                sym.is_save = True

        # DATA statements implicitly imply SAVE (Fortran standard).
        # Variables initialized via DATA retain their values across calls.
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") != "DataStmt":
                continue
            for t in stmt.get("targets", []):
                vname = None
                if isinstance(t, str):
                    vname = t.lower()
                elif isinstance(t, dict):
                    tt = t.get("__type__", "")
                    if tt == "Identifier":
                        vname = t.get("name", "").lower()
                    elif tt == "ArrayRef":
                        vname = t.get("name", "").lower()
                    elif tt == "SubstringRef":
                        inner = t.get("target", {})
                        if isinstance(inner, dict):
                            vname = inner.get("name", "").lower()
                    elif tt == "ImpliedDo":
                        body_n = t.get("body", {})
                        if isinstance(body_n, dict):
                            vname = body_n.get("name", "").lower()
                if vname and vname in ctx.global_symbols:
                    ctx.global_symbols[vname].is_save = True

        # ── -fno-automatic: all local variables are implicitly SAVE'd ──
        if ctx.fno_automatic:
            _utype = unit.get("__type__", "")
            if _utype in ("Subroutine", "Function"):
                param_names = {hp.get("name", "").lower() for hp in unit.get("params", []) if hp.get("name")}
                unit_name = unit.get("name", "").lower() if unit.get("name") else ""
                result_name = unit.get("result_name", "").lower() if unit.get("result_name") else ""
                for vname, sym in list(ctx.global_symbols.items()):
                    if sym is None:
                        continue
                    if vname in param_names:
                        continue
                    if vname == unit_name or vname == result_name:
                        continue
                    if sym.is_parameter or sym.is_common or sym.is_external:
                        continue
                    sym.is_save = True

        for child in unit.get("contains", []):
            self._scan(child, ctx)
