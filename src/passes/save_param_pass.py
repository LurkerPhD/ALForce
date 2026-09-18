"""
SaveParamPass — register SAVE and PARAMETER attributes in symtab.

Walks all HIR units to find SAVE and PARAMETER declarations and
marks corresponding symbols in ctx.global_symbols.
Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
from typing import List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult, flags_for_file
from src.hir.nodes import HirUnitKind, HirDeclaration, HirDataStmt, HirUnit, HirStmt


class SaveParamPass(Pass):
    """Register SAVE and PARAMETER attributes from declarations.

    Modifies ctx.global_symbols in-place.
    """

    name = "save-param"
    description = "Register SAVE and PARAMETER symbol attributes"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "hir_units", "module_use_map",
                          "external_module_use"}
    produces: Set[str] = {"global_symbols"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        for hu in ctx.hir_units:
            ctx.global_symbols.set_current_unit(hu.name.lower(),
                file_id=hu.file_id or "")
            self._scan_hir(hu, ctx)
        ctx.global_symbols.set_current_unit(None)

        return PassResult.success(input_data)

    def _scan_hir(self, hu: HirUnit, ctx: PassContext) -> None:
        body = hu.body
        bare_save = self._scan_save_declarations(body, ctx)
        if bare_save:
            self._mark_bare_save_locals(hu, ctx)
        self._mark_initialized_save(body, ctx)
        self._mark_data_save(body, ctx)
        self._mark_fno_automatic_save(hu, ctx)

        for child in getattr(hu, 'contains', []):
            if getattr(child, 'name', None):
                ctx.global_symbols.set_current_unit(
                    child.name.lower(), host_name=hu.name.lower(),
                    file_id=hu.file_id or "")
                self._scan_hir(child, ctx)
                ctx.global_symbols.set_current_unit(
                    hu.name.lower() if hu.name else None,
                    file_id=hu.file_id or "")
            else:
                self._scan_hir(child, ctx)

    @staticmethod
    def _scan_save_declarations(body: List[HirStmt], ctx: PassContext) -> bool:
        """Scan SAVE/PARAMETER declarations; True when a bare SAVE was seen."""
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
        return bare_save

    def _mark_bare_save_locals(self, hu: HirUnit, ctx: PassContext) -> None:
        """Mark all of the unit's locals SAVE (bare SAVE statement).

        Read the unit-scope symbol table (the authority) exactly like
        ``_mark_fno_automatic_save`` — the HIR declaration walk misses
        implicitly-typed locals (never-declared names referenced in the
        body), which a bare SAVE must save too.  The scope holds params,
        COMMON members and USE-imported names as well; they are filtered
        exactly as the -fno-automatic sibling does.
        """
        param_names = {p.name.lower() for p in hu.params if p.name}
        entry_param_names = {
            ep.name.lower() for e in hu.entries for ep in e.params if ep.name
        }
        unit_name = hu.name.lower() if hu.name else ""
        result_name = hu.result_name.lower() if hu.result_name else ""
        unit_key = (hu.file_id, hu.name.lower())
        use_imported = set((ctx.module_use_map or {}).get(unit_key, []))
        use_imported |= set((ctx.external_module_use or {}).get(
            unit_key, {}).keys())
        for vname in ctx.global_symbols.current_scope_keys():
            sym = ctx.global_symbols.lookup_current(vname)
            if sym is None:
                continue
            if vname in param_names or vname in entry_param_names:
                continue
            if vname in use_imported:
                continue  # module-defined — never a unit-local SAVE
            if vname == unit_name or vname == result_name:
                continue
            if sym.is_parameter or sym.is_common or sym.is_external:
                continue
            sym.is_save = True

    @staticmethod
    def _mark_initialized_save(body: List[HirStmt], ctx: PassContext) -> None:
        """F90 initialized data objects implicitly imply SAVE."""
        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if stmt.is_meta:
                continue
            for sym in stmt.variables:
                if sym.init_value is not None:
                    vname = sym.name.lower()
                    if vname and vname in ctx.global_symbols:
                        gs_sym = ctx.global_symbols[vname]
                        if gs_sym.is_parameter:
                            continue  # named constant — no storage, no SAVE
                        gs_sym.is_save = True

    @staticmethod
    def _mark_data_save(body: List[HirStmt], ctx: PassContext) -> None:
        """DATA statements implicitly imply SAVE (not for COMMON variables)."""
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

    def _mark_fno_automatic_save(self, hu: HirUnit, ctx: PassContext) -> None:
        """-fno-automatic: mark THIS unit's own locals SAVE'd."""
        if not flags_for_file(ctx, hu.file_id).fno_automatic:
            return
        if hu.kind not in (HirUnitKind.SUBROUTINE, HirUnitKind.FUNCTION):
            return
        param_names = {p.name.lower() for p in hu.params if p.name}
        # ENTRY dummy arguments are caller-supplied (like params) and must
        # not be SAVE'd; the hoist side skips them, but the flag must stay
        # accurate.
        entry_param_names = {
            ep.name.lower() for e in hu.entries for ep in e.params if ep.name
        }
        unit_name = hu.name.lower() if hu.name else ""
        result_name = hu.result_name.lower() if hu.result_name else ""
        # USE-imported names are defined by their module — a PARAMETER is
        # inlined, a variable is referenced through the mangled
        # F2C_ABI_MODULE symbol / an ``auto &`` alias binding (bind_module_aliases),
        # never through a unit-local declaration.  Marking them SAVE'd here
        # hoists a duplicate file-scope ``static`` definition (dead storage,
        # and for arrays a bare extent reference invisible across TUs — e.g.
        # SUBCASE_PROC's CCELDT using SCONTR's MELDTS), so they must be
        # skipped exactly like params / COMMON / EXTERNAL.
        unit_key = (hu.file_id, hu.name.lower())
        use_imported = set((ctx.module_use_map or {}).get(unit_key, []))
        use_imported |= set((ctx.external_module_use or {}).get(
            unit_key, {}).keys())
        # Mark ONLY this unit's own locals — the merged flat view resolves a
        # same-named variable to the LAST scope that declared it.  Hoisting
        # reads is_save per unit through ``gs.get()`` (unit scope first), so
        # the SAVE flag must live on THIS unit's symbol.
        for vname in ctx.global_symbols.current_scope_keys():
            sym = ctx.global_symbols.lookup_current(vname)
            if sym is None:
                continue
            if vname in param_names or vname in entry_param_names:
                continue
            if vname in use_imported:
                continue  # module-defined — never a unit-local SAVE
            if vname == unit_name or vname == result_name:
                continue
            if sym.is_parameter or sym.is_common or sym.is_external:
                continue
            sym.is_save = True
