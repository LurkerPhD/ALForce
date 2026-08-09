"""
BlockDataPass — extract BlockData DATA initialization information.

Populates ``ctx.blockdata_inits``: [{common_name, vars, inits}, ...]
Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.

A single BLOCK DATA unit may declare several COMMON blocks; each COMMON
block is an independent storage unit, so each gets its own entry and the
DATA initializers are grouped by the COMMON block their target belongs to.
"""

from __future__ import annotations
import re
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

            # The BLOCK DATA unit's OWN type declarations are authoritative for
            # the COMMON members it initializes (Fortran requires a BLOCK DATA
            # unit to declare the type of every DATA object).  Resolving via
            # ctx.global_symbols is fragile: unnamed BLOCK DATA units share the
            # previous unit's scope, so a same-named member may resolve to an
            # implicit type (e.g. REAL) instead of the declared one.
            unit_types = self._unit_type_map(hu)

            # One group per COMMON block declared in this unit.  COMMON and
            # DATA statements may interleave in any order, so the groups are
            # built in a first pass and the DATA targets are routed to their
            # group by member name in a second pass.
            groups: List[dict] = []          # [{"common_name", "vars"}]
            var_to_group: Dict[str, int] = {}
            group_data_maps: List[Dict[str, Any]] = []

            for stmt in hu.body:
                if isinstance(stmt, HirDeclaration) and stmt.var_type == "COMMON":
                    gidx = len(groups)
                    common_vars = []
                    for sym in stmt.variables:
                        vname, vtype, vdims = self._member_info(sym, unit_types, ctx)
                        common_vars.append((vname, vtype, vdims))
                        var_to_group[vname] = gidx
                    groups.append({"common_name": stmt.common_name, "vars": common_vars})
                    group_data_maps.append({})
                elif isinstance(stmt, HirDataStmt):
                    self._collect_hir_data(stmt, group_data_maps, var_to_group)

            for gidx, group in enumerate(groups):
                data_inits = group_data_maps[gidx]
                if data_inits and group["common_name"]:
                    blockdata_inits.append({
                        "common_name": group["common_name"],
                        "unit_name": hu.name or "",
                        "vars": group["vars"],
                        "inits": data_inits,
                        "source_file": hu.source_file or "",
                    })

        ctx.blockdata_inits = blockdata_inits
        return PassResult.success(input_data)

    @staticmethod
    def _target_base(tname: str) -> str:
        """DATA target base name: 'kb(3)' → 'kb', 'ia' → 'ia'."""
        m = re.match(r'^(\w[\w]*)\s*\(', tname)
        return m.group(1).lower() if m else tname.lower()

    def _member_info(self, sym, unit_types: Dict[str, str], ctx) -> tuple:
        """Resolve (name, fortran_type, dims) for one COMMON member.

        Prefers the unit's own declaration, then falls back to the
        (scope-fragile) global symbol lookup.
        """
        vname = sym.name.lower()
        vtype = sym.fortran_type or "INTEGER"
        global_sym = None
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
            elif global_sym is not None and hasattr(global_sym, 'cpp_type') and global_sym.cpp_type:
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
        return vname, vtype, vdims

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
    def _collect_hir_data(stmt: HirDataStmt, group_data_maps: List[Dict[str, Any]],
                          var_to_group: Dict[str, int]) -> None:
        """Extract DATA initializer pairs from a HIR DataStmt, routing each
        target to the COMMON group that owns it (by member base name).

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
            tname = p.target.lower()
            gidx = var_to_group.get(BlockDataPass._target_base(tname))
            if gidx is not None:
                group_data_maps[gidx][tname] = list(p.array_values)
            return
        # Multiple pairs with the same target: combine as array init
        if len(pairs) > 1 and all(p.target == pairs[0].target for p in pairs):
            tname = pairs[0].target.lower()
            all_vals = []
            for p in pairs:
                if p.array_values:
                    all_vals.extend(list(p.array_values))
                elif p.value is not None:
                    all_vals.append(p.value)
            if all_vals:
                gidx = var_to_group.get(BlockDataPass._target_base(tname))
                if gidx is not None:
                    group_data_maps[gidx][tname] = all_vals
        else:
            for p in pairs:
                tname = p.target.lower()
                gidx = var_to_group.get(BlockDataPass._target_base(tname))
                if gidx is None:
                    continue
                if p.array_values:
                    group_data_maps[gidx][tname] = list(p.array_values)
                elif p.value is not None:
                    group_data_maps[gidx][tname] = p.value
