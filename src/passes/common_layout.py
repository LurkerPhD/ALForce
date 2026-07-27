"""
CommonLayoutPass — Compute COMMON block byte offsets and member types.

Populates ``ctx.common_layouts`` with::

    {common_name_lower: {"cpp_name": str, "size": int, "members": [...]}}

Input:  parse_result dict
Output: same parse_result dict
"""

from __future__ import annotations
from typing import Dict

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.type_mapping import TypeMappingFlags


class CommonLayoutPass(Pass):
    """Compute COMMON block byte offsets from body declarations."""

    name = "common-layout"
    description = "Compute COMMON block byte offsets and member types"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "parse_result"}
    produces: Set[str] = {"common_layouts"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        layouts: Dict[str, dict] = {}
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width)
        symbols = ctx.global_symbols

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                self._scan_unit(unit, layouts, flags, symbols)

        ctx.common_layouts = layouts
        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, layouts: Dict[str, dict],
                    flags: TypeMappingFlags,
                    symbols: dict = None):
        """Scan a unit body for COMMON declarations."""
        body = unit.get("body", [])

        # Pre-scan the unit body for DIMENSION declarations and type declarations
        # with array dimensions. This gives per-unit dimensions for COMMON variables
        # that are declared via standalone DIMENSION statements, avoiding reliance on
        # the flat global_symbols table which may have dimensions from a different unit.
        unit_var_dims: Dict[str, list] = {}
        for stmt in body:
            if not (isinstance(stmt, dict) and stmt.get("__type__") == "Declaration"):
                continue
            vt = stmt.get("var_type", "")
            if vt in ("COMMON", "PARAMETER", "IMPLICIT", "EXTERNAL", "SAVE"):
                continue
            for vi in stmt.get("variables", []):
                vn = vi.get("name", "").lower()
                if not vn:
                    continue
                dims = vi.get("dimension")
                if dims and len(dims) > 0:
                    unit_var_dims[vn] = dims

        for stmt in body:
            if not (isinstance(stmt, dict) and stmt.get("__type__") == "Declaration"):
                continue
            if stmt.get("var_type") != "COMMON":
                continue
            common_name = stmt.get("common_name", "")
            cpp_name = "__BLNK__" if not common_name else f"{common_name.lower()}_"
            key = common_name.lower() if common_name else "_blank_"

            members = []
            offset = 0
            for vi in stmt.get("variables", []):
                vname = vi.get("name", "").lower()
                if not vname:
                    continue
                # Use global_symbols if available (more accurate type/dim info)
                sym = symbols.get(vname) if symbols else None
                if sym:
                    # Resolve Fortran type from CppType if not stored
                    if sym.fortran_type:
                        vtype = sym.fortran_type
                        # Preserve character length (e.g. "CHARACTER" → "CHARACTER*80")
                        if vtype == "CHARACTER" and hasattr(sym, 'cpp_type') and sym.cpp_type:
                            from src.cpp_ir.cpp_types import CppStringType, CppArrayType
                            ct = sym.cpp_type
                            if isinstance(ct, CppStringType) and ct.length > 1:
                                vtype = f"CHARACTER*{ct.length}"
                            elif isinstance(ct, CppArrayType) and isinstance(ct.element_type, CppStringType) and ct.element_type.length > 1:
                                vtype = f"CHARACTER*{ct.element_type.length}"
                    elif hasattr(sym.cpp_type, 'name') and sym.cpp_type.name:
                        cn = sym.cpp_type.name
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
                    # Encode kind info from cpp_type into vtype for non-default
                    # kinds (e.g. INTEGER*2 → "INTEGER*2") so that downstream
                    # passes compute correct sizes and C++ type mappings.
                    if sym and hasattr(sym, 'cpp_type') and sym.cpp_type:
                        ct = sym.cpp_type
                        # CppArrayType wraps the element type; extract it
                        if hasattr(ct, 'element_type'):
                            ct = ct.element_type
                        if hasattr(ct, 'size') and hasattr(ct, 'name'):
                            if vtype == "INTEGER" and ct.size != flags.int_width:
                                vtype = f"INTEGER*{ct.size}"
                            elif vtype == "REAL" and ct.size != flags.real_width:
                                vtype = f"REAL*{ct.size}"
                    # For COMMON block members, prefer dimension info
                    # from the actual declaration statement (parse tree).
                    # A variable may appear in multiple COMMON blocks with
                    # different dimensions (e.g. scalar in /cmn1/, array in
                    # /cmn2/), so global_symbols is NOT authoritative.
                    # However, when the COMMON statement omits dimensions
                    # (``[]`` in the parse tree), fall back first to the
                    # per-unit DIMENSION declarations, then to the symbol
                    # table.
                    parse_dims = vi.get("dimension", None)
                    if parse_dims is not None and len(parse_dims) > 0:
                        # Check if parse tree dimensions contain symbolic
                        # (string) entries (e.g. PARAMETER references like
                        # "ld"). If so, use the resolved HIR symbol
                        # dimensions instead.
                        has_symbolic = False
                        for d in parse_dims:
                            if isinstance(d, list):
                                for sub in d:
                                    if isinstance(sub, str):
                                        has_symbolic = True
                                        break
                            elif isinstance(d, str):
                                has_symbolic = True
                        if has_symbolic and sym and sym.is_array and sym.dimensions \
                           and not (hasattr(sym, 'common_name') and sym.common_name \
                                    and sym.common_name != key):
                            mdims = []
                            for d in sym.dimensions:
                                if d.upper is not None:
                                    mdims.append([d.upper])
                                elif d.lower is not None:
                                    mdims.append([d.lower])
                                else:
                                    mdims.append([])
                        else:
                            # Parse tree explicitly lists non-empty dimensions
                            # ([[2]] = array of 2)
                            mdims = parse_dims
                    elif vname in unit_var_dims:
                        # Use per-unit DIMENSION declaration dimensions,
                        # which are authoritative for this unit regardless
                        # of what global_symbols says from a different unit.
                        mdims = unit_var_dims[vname]
                    elif sym and sym.is_array:
                        # Only inherit array dimensions from global_symbols if the
                        # symbol belongs to the SAME common block. If it belongs to
                        # a DIFFERENT common block, it's a separate variable with
                        # the same name — treat as scalar.
                        if hasattr(sym, 'common_name') and sym.common_name \
                           and sym.common_name != key:
                            mdims = []
                        else:
                            mdims = []
                            for d in sym.dimensions:
                                if d.upper is not None:
                                    mdims.append([d.upper])
                                elif d.lower is not None:
                                    mdims.append([d.lower])
                                else:
                                    mdims.append([])
                    else:
                        mdims = []
                else:
                    vtype = vi.get("type", "")
                    if not vtype:
                        vtype = 'INTEGER' if vname and vname[0] in 'ijklmn' else 'REAL'
                    mdims = vi.get("dimension", [])
                # For Cray pointer variables in COMMON, use f2c_i8 (8 bytes) type
                # instead of the Fortran implicit type (REAL/INTEGER, 4 bytes).
                if sym and hasattr(sym, 'cpp_type') and sym.cpp_type and \
                   hasattr(sym.cpp_type, 'name') and sym.cpp_type.name == 'f2c_i8':
                    vtype = 'INTEGER'
                    elem_size = 8
                else:
                    elem_size = self._fort_type_size(vtype, flags)
                # Handle arrays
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

        # Recurse into CONTAINS
        for child in unit.get("contains", []):
            self._scan_unit(child, layouts, flags, symbols)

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
        # Handle kind-suffixed types like INTEGER*2, REAL*4, COMPLEX*8, LOGICAL*1
        m = re.match(r'(INTEGER|REAL|COMPLEX|LOGICAL)\*(\d+)', ftype)
        if m:
            return int(m.group(2))
        return flags.int_width
