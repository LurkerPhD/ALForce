"""
SaveParamPass — register SAVE and PARAMETER attributes in symtab.

Walks all HIR units to find SAVE and PARAMETER declarations and
marks corresponding symbols in ctx.global_symbols.
Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirUnitKind, HirDeclaration, HirDataStmt


class SaveParamPass(Pass):
    """Register SAVE and PARAMETER attributes from declarations.

    Modifies ctx.global_symbols in-place.
    """

    name = "save-param"
    description = "Register SAVE and PARAMETER symbol attributes"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "hir_units"}
    produces: Set[str] = {"global_symbols"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        for hu in ctx.hir_units:
            ctx.global_symbols.set_current_unit(hu.name.lower())
            self._scan_hir(hu, ctx)
        ctx.global_symbols.set_current_unit(None)

        return PassResult.success(input_data)

    def _scan_hir(self, hu, ctx: PassContext):
        body = hu.body
        bare_save = False

        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            vt = stmt.var_type
            attributes = [a.upper() for a in stmt.attributes]

            if vt == "SAVE":
                if not stmt.variables:
                    bare_save = True
                else:
                    for sym in stmt.variables:
                        vname = sym.name.lower()
                        if vname and vname in ctx.global_symbols:
                            ctx.global_symbols[vname].is_save = True
            if vt == "PARAMETER" or "PARAMETER" in attributes:
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if vname and vname in ctx.global_symbols:
                        ctx.global_symbols[vname].is_parameter = True

        if bare_save:
            unit_name = hu.name.lower() if hu.name else ""
            param_names = {p.name.lower() for p in hu.params if p.name}
            result_name = hu.result_name.lower() if hu.result_name else ""

            local_var_names = set()
            for stmt in body:
                if not isinstance(stmt, HirDeclaration):
                    continue
                vt = stmt.var_type.upper()
                if vt in ("EXTERNAL", "PARAMETER", "COMMON", "IMPLICIT", "NAMELIST"):
                    continue
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if vname:
                        local_var_names.add(vname)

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

        # F90 initialized data objects implicitly imply SAVE
        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            vt = stmt.var_type.upper()
            if vt in ("SAVE", "PARAMETER", "EXTERNAL", "COMMON", "IMPLICIT", "NAMELIST"):
                continue
            for sym in stmt.variables:
                if sym.init_value is not None:
                    vname = sym.name.lower()
                    if vname and vname in ctx.global_symbols:
                        ctx.global_symbols[vname].is_save = True

        # DATA statements implicitly imply SAVE (but not for COMMON variables)
        for stmt in body:
            if not isinstance(stmt, HirDataStmt):
                continue
            for pair in stmt.pairs:
                vname = pair.target.lower()
                if vname and vname in ctx.global_symbols:
                    gs_sym = ctx.global_symbols[vname]
                    if gs_sym.is_common:
                        continue
                    gs_sym.is_save = True

        # -fno-automatic
        if ctx.fno_automatic:
            if hu.kind in (HirUnitKind.SUBROUTINE, HirUnitKind.FUNCTION):
                param_names = {p.name.lower() for p in hu.params if p.name}
                # ENTRY dummy arguments are not local variables — they are
                # caller-supplied (like the unit's own params) and must not
                # be SAVE'd.  They are registered in the host unit's scope
                # (symbol_collector), so this scope walk would otherwise mark
                # them; the hoist side (LowerToCppIRPass entry_param_names)
                # skips them, but the flag itself must stay accurate.
                entry_param_names = {
                    ep.name.lower()
                    for e in hu.entries for ep in e.params if ep.name
                }
                unit_name = hu.name.lower() if hu.name else ""
                result_name = hu.result_name.lower() if hu.result_name else ""
                # Mark ONLY this unit's own locals — the merged flat view
                # (``items()``) resolves a same-named variable to the LAST
                # scope that declared it, so every other unit's local with
                # that name would stay unmarked.  Hoisting (LowerToCppIRPass)
                # reads is_save per unit through ``gs.get()`` (unit scope
                # first), so the SAVE flag must live on THIS unit's symbol.
                for vname in ctx.global_symbols.current_scope_keys():
                    sym = ctx.global_symbols.lookup_current(vname)
                    if sym is None:
                        continue
                    if vname in param_names or vname in entry_param_names:
                        continue
                    if vname == unit_name or vname == result_name:
                        continue
                    if sym.is_parameter or sym.is_common or sym.is_external:
                        continue
                    sym.is_save = True

        for child in getattr(hu, 'contains', []):
            if getattr(child, 'name', None):
                ctx.global_symbols.set_current_unit(child.name.lower())
                self._scan_hir(child, ctx)
                ctx.global_symbols.set_current_unit(hu.name.lower() if hu.name else None)
            else:
                self._scan_hir(child, ctx)
