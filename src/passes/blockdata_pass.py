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
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = {"blockdata_inits"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        blockdata_inits = []

        for hu in ctx.hir_units:
            if hu.kind != HirUnitKind.BLOCK_DATA:
                continue
            common_name = ""
            common_vars = []
            data_inits: Dict[str, Any] = {}

            # The BLOCK DATA unit's OWN type declarations are authoritative for
            # the COMMON members it initializes (Fortran requires a BLOCK DATA
            # unit to declare the type of every DATA object).  Resolving via
            # ctx.global_symbols is fragile: unnamed BLOCK DATA units share the
            # previous unit's scope, so a same-named member may resolve to an
            # implicit type (e.g. REAL) instead of the declared one.
            unit_types = self._unit_type_map(hu)

            for stmt in hu.body:
                if isinstance(stmt, HirDeclaration) and stmt.var_type == "COMMON":
                    common_name = stmt.common_name
                    for sym in stmt.variables:
                        vname = sym.name.lower()
                        vtype = sym.fortran_type or "INTEGER"
                        # Prefer the unit's own declaration, then fall back to
                        # the (scope-fragile) global symbol lookup.
                        if vname in unit_types:
                            vtype = unit_types[vname]
                        else:
                            global_sym = ctx.global_symbols.get(vname)
                            if global_sym and global_sym.fortran_type:
                                # Meta declarations carry fortran_type=""
                                # (ast_to_hir) — only genuine types reach here.
                                vtype = global_sym.fortran_type
                        # Augment CHARACTER type with length from cpp_type
                        if vtype == "CHARACTER" and hasattr(sym, 'cpp_type') and sym.cpp_type:
                            ct = sym.cpp_type
                            if hasattr(ct, 'element_type'):
                                ct = ct.element_type
                            if hasattr(ct, 'length') and ct.length > 1:
                                vtype = f"CHARACTER*{ct.length}"
                            elif hasattr(global_sym, 'cpp_type') and global_sym.cpp_type:
                                gct = global_sym.cpp_type
                                if hasattr(gct, 'element_type'):
                                    gct = gct.element_type
                                if hasattr(gct, 'length') and gct.length > 1:
                                    vtype = f"CHARACTER*{gct.length}"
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
                    "unit_name": hu.name or "",
                    "vars": common_vars,
                    "inits": data_inits,
                    "source_file": hu.source_file or "",
                })

        ctx.blockdata_inits = blockdata_inits
        return PassResult.success(input_data)

    @classmethod
    def _unit_type_map(cls, hu) -> Dict[str, str]:
        """Map member name → effective Fortran type string from the unit's
        own type declarations (non-COMMON statements in the body)."""
        from src.cpp_ir.cpp_types import CppStringType, CppArrayType
        type_map: Dict[str, str] = {}
        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration):
                continue
            # Meta statements (PARAMETER/COMMON/DIMENSION/SAVE/EXTERNAL/
            # NAMELIST/IMPLICIT) carry a keyword, not a Fortran type —
            # classified once at AST→HIR time (HirDeclaration.is_meta).
            if stmt.is_meta:
                continue
            vt = stmt.var_type.upper()
            for sym in stmt.variables:
                vname = sym.name.lower()
                if not vname:
                    continue
                if vt == "CHARACTER":
                    length = 0
                    ct = sym.cpp_type
                    if isinstance(ct, CppStringType):
                        length = ct.length
                    elif isinstance(ct, CppArrayType) and isinstance(ct.element_type, CppStringType):
                        length = ct.element_type.length
                    if length <= 0 and stmt.length and stmt.length > 0:
                        length = stmt.length
                    type_map[vname] = f"CHARACTER*{length}" if length > 1 else "CHARACTER"
                elif vt in ("INTEGER", "REAL", "COMPLEX", "LOGICAL") and stmt.kind:
                    type_map[vname] = f"{vt}*{stmt.kind}"
                else:
                    type_map[vname] = vt
        return type_map

    @staticmethod
    def _collect_hir_data(stmt: HirDataStmt, data_map: Dict[str, Any]):
        """Extract DATA initializer pairs from a HIR DataStmt.

        Values are kept as HIR expression nodes (with ``lit_type``) so
        downstream passes can distinguish HOLLERITH from numeric literals.
        Array-valued initializers (a single target consuming multiple values,
        e.g. ``DATA A / 1, 2, 3 /``) are stored as value lists and expanded
        element-by-element by BlockDataGenPass.
        """
        pairs = stmt.pairs
        if not pairs:
            return
        # Single target with multiple values: array init (DATA A /1,2,3/)
        if len(pairs) == 1 and pairs[0].array_values:
            p = pairs[0]
            data_map[p.target.lower()] = list(p.array_values)
            return
        # Multiple pairs with the same target: combine as array init
        if len(pairs) > 1 and all(p.target == pairs[0].target for p in pairs):
            tname = pairs[0].target.lower()
            all_vals = [p.value for p in pairs if p.value is not None]
            if all_vals:
                data_map[tname] = all_vals
        else:
            for p in pairs:
                tname = p.target.lower()
                if p.value is not None:
                    data_map[tname] = p.value
