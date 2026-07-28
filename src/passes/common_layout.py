"""
CommonLayoutPass — Compute COMMON block byte offsets and member types.

Populates ``ctx.common_layouts`` with::

    {common_name_lower: {"cpp_name": str, "size": int, "members": [...]}}

Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
from typing import Dict

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.type_mapping import TypeMappingFlags
from src.hir.nodes import HirUnitKind, HirDeclaration, HirSymbol, HirDim


class CommonLayoutPass(Pass):
    """Compute COMMON block byte offsets from body declarations."""

    name = "common-layout"
    description = "Compute COMMON block byte offsets and member types"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "hir_units"}
    produces: Set[str] = {"common_layouts"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        layouts: Dict[str, dict] = {}
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width)
        symbols = ctx.global_symbols

        for hu in ctx.hir_units:
            self._scan_hir_unit(hu, layouts, flags, symbols)

        ctx.common_layouts = layouts
        return PassResult.success(input_data)

    def _scan_hir_unit(self, hu, layouts: Dict[str, dict],
                        flags: TypeMappingFlags, symbols: dict = None):
        """Scan a HIR unit body for COMMON declarations."""
        body = hu.body

        # Pre-scan for per-unit DIMENSION declarations
        unit_var_dims: Dict[str, list] = {}
        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            vt = stmt.var_type
            if vt in ("COMMON", "PARAMETER", "IMPLICIT", "EXTERNAL", "SAVE"):
                continue
            for sym in stmt.variables:
                vn = sym.name.lower()
                if not vn:
                    continue
                if sym.is_array and sym.dimensions:
                    dim_list = []
                    for d in sym.dimensions:
                        if d.upper is not None:
                            dim_list.append([d.upper])
                        elif d.lower is not None:
                            dim_list.append([d.lower])
                        else:
                            dim_list.append([])
                    unit_var_dims[vn] = dim_list

        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if stmt.var_type != "COMMON":
                continue
            common_name = stmt.common_name
            from src.cpp_ir.emitter import emit_abi_func_name
            cpp_name = "__BLNK__" if not common_name else emit_abi_func_name(common_name)
            key = common_name.lower() if common_name else "_blank_"

            members = []
            offset = 0
            for sym in stmt.variables:
                vname = sym.name.lower()
                if not vname:
                    continue
                gs_sym = symbols.get(vname) if symbols else None

                vtype, mdims = self._resolve_common_member(
                    vname, sym, gs_sym, stmt, unit_var_dims, key, flags)

                if gs_sym and hasattr(gs_sym, 'cpp_type') and gs_sym.cpp_type and \
                   hasattr(gs_sym.cpp_type, 'name') and gs_sym.cpp_type.name == 'f2c_i8':
                    vtype = 'INTEGER'
                    elem_size = 8
                else:
                    elem_size = self._fort_type_size(vtype, flags)

                total_size = elem_size
                for d in mdims:
                    if isinstance(d, list) and len(d) >= 2:
                        lo, hi = d[0], d[-1]
                        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                            total_size *= (int(hi) - int(lo) + 1)
                    elif isinstance(d, list) and len(d) == 1 and isinstance(d[0], (int, float)):
                        total_size *= int(d[0])
                    elif isinstance(d, (int, float)):
                        total_size *= int(d)

                members.append({
                    "name": vname,
                    "fortran_type": vtype,
                    "offset": offset,
                    "size": total_size,
                    "dimensions": mdims,
                })
                offset += total_size

            if key not in layouts:
                layouts[key] = {"cpp_name": cpp_name, "size": 0, "members": []}
            layouts[key]["size"] = max(layouts[key]["size"], offset)
            existing_names = {m["name"] for m in layouts[key]["members"]}
            for m in members:
                if m["name"] not in existing_names:
                    layouts[key]["members"].append(m)

        for child in getattr(hu, 'contains', []):
            self._scan_hir_unit(child, layouts, flags, symbols)

    def _resolve_common_member(self, vname: str, sym: HirSymbol,
                                gs_sym, decl_stmt: HirDeclaration,
                                unit_var_dims: Dict[str, list],
                                common_key: str,
                                flags: TypeMappingFlags):
        """Resolve Fortran type string and dimension list for a COMMON member.

        Returns (vtype, mdims) following the same priority chain as
        the original raw-AST version but reading from HIR symbols.
        """
        # Determine base vtype from the HIR symbol
        if gs_sym and gs_sym.fortran_type:
            vtype = gs_sym.fortran_type
            if vtype == "CHARACTER":
                from src.cpp_ir.cpp_types import CppStringType, CppArrayType
                ct = gs_sym.cpp_type
                if isinstance(ct, CppStringType) and ct.length > 1:
                    vtype = f"CHARACTER*{ct.length}"
                elif isinstance(ct, CppArrayType) and isinstance(ct.element_type, CppStringType) and ct.element_type.length > 1:
                    vtype = f"CHARACTER*{ct.element_type.length}"
        elif gs_sym and gs_sym.cpp_type:
            from src.cpp_ir.cpp_types import CppArrayType, CppStringType
            ct = gs_sym.cpp_type
            if isinstance(ct, CppArrayType):
                ct = ct.element_type
            if isinstance(ct, CppStringType):
                vtype = f"CHARACTER*{ct.length}" if ct.length > 1 else "CHARACTER"
            elif hasattr(ct, 'name') and ct and ct.name:
                cn = ct.name
                if cn in ('f2c_integer', 'f2c_i8', 'int', 'long'):
                    vtype = 'INTEGER'
                elif cn in ('f2c_real', 'float'):
                    vtype = 'REAL'
                elif cn in ('f2c_double', 'double'):
                    vtype = 'DOUBLE PRECISION'
                elif cn in ('f2c_logical', 'bool'):
                    vtype = 'LOGICAL'
                elif cn.startswith('f2c_complex'):
                    vtype = 'COMPLEX'
                elif cn.startswith('char'):
                    vtype = 'CHARACTER'
                else:
                    vtype = 'INTEGER'
            else:
                vtype = 'INTEGER' if vname and vname[0] in 'ijklmn' else 'REAL'
        else:
            vtype = 'INTEGER' if vname and vname[0] in 'ijklmn' else 'REAL'

        # Encode kind info from cpp_type
        if gs_sym and hasattr(gs_sym, 'cpp_type') and gs_sym.cpp_type:
            ct = gs_sym.cpp_type
            if hasattr(ct, 'element_type'):
                ct = ct.element_type
            if hasattr(ct, 'size') and hasattr(ct, 'name'):
                if vtype == "INTEGER" and ct.size != flags.int_width:
                    vtype = f"INTEGER*{ct.size}"
                elif vtype == "REAL" and ct.size != flags.real_width:
                    vtype = f"REAL*{ct.size}"

        # Resolve dimensions from HIR symbols
        sym_dims = sym.dimensions if sym.is_array else []
        has_hir_dims = bool(sym_dims)

        if has_hir_dims:
            mdims = []
            for d in sym_dims:
                if d.upper is not None:
                    mdims.append([d.upper])
                elif d.lower is not None:
                    mdims.append([d.lower])
                else:
                    mdims.append([])
        elif vname in unit_var_dims:
            mdims = unit_var_dims[vname]
        elif gs_sym and gs_sym.is_array and gs_sym.dimensions:
            mdims = []
            for d in gs_sym.dimensions:
                if d.upper is not None:
                    mdims.append([d.upper])
                elif d.lower is not None:
                    mdims.append([d.lower])
                else:
                    mdims.append([])
            # If the global_symbol has a different common block,
            # the dimensions belong to that block, not this one
            if hasattr(gs_sym, 'common_name') and gs_sym.common_name \
               and gs_sym.common_name != common_key:
                mdims = []
        else:
            mdims = []

        return vtype, mdims

    @staticmethod
    def _fort_type_size(ftype: str, flags: TypeMappingFlags) -> int:
        import re
        if ftype in ("INTEGER",):
            return flags.int_width
        if ftype in ("REAL",):
            return flags.real_width
        if ftype in ("DOUBLE PRECISION", "DOUBLE"):
            return 8
        if ftype in ("COMPLEX",):
            return flags.real_width * 2
        if ftype in ("LOGICAL",):
            return flags.int_width
        if ftype == "CHARACTER":
            return 1
        if ftype.startswith("CHARACTER*"):
            m = re.search(r'\*(\d+)', ftype)
            if m:
                return int(m.group(1))
            return 1
        m = re.match(r'(INTEGER|REAL|COMPLEX|LOGICAL)\*(\d+)', ftype)
        if m:
            return int(m.group(2))
        return flags.int_width
