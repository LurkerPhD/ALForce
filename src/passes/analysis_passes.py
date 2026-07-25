"""
Analysis passes extracted from FortranToCppTransformer.

Each pass computes one piece of cross-unit information that the
transformer previously computed during ``transform_file`` Phase 1.
By running these as independent passes BEFORE the lowering pass,
the transformer can consume the pre-computed data from ctx instead
of re-deriving it.

Passes in this module:
  - CommonLayoutPass    — COMMON block byte offsets and member types
  - FormatCollectorPass — FORMAT statement label → format string mapping
  - CrossFileMapPass    — function → defining file mapping
  - CharLenPass         — CHARACTER*(*) parameter detection
  - CallArgCountPass    — max actual arguments per callee
"""

from __future__ import annotations
from typing import Dict, List, Any, Optional

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector, SourceLocation
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType,
)
from src.cpp_ir.nodes import CppCommonBlock, CppCommonMember
from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
from src.ast_nodes import FortranType


# ═══════════════════════════════════════════════════════════════════
# CommonLayoutPass
# ═══════════════════════════════════════════════════════════════════

class CommonLayoutPass(Pass):
    """Compute COMMON block byte offsets from body declarations.

    Populates ``ctx.common_layouts`` with:
        {common_name_lower: {"size": int, "members": [...]}}

    Input:  parse_result dict
    Output: same parse_result dict
    """

    name = "common-layout"
    description = "Compute COMMON block byte offsets and member types"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        layouts: Dict[str, dict] = {}
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width)
        symbols = getattr(ctx, 'global_symbols', {})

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
        for stmt in body:
            if not (isinstance(stmt, dict) and stmt.get("__type__") == "Declaration"):
                continue
            if stmt.get("var_type") != "COMMON":
                continue
            common_name = stmt.get("common_name", "")
            cpp_name = "__BLNK__" if not common_name else f"{common_name.lower()}_"
            key = common_name.lower() if common_name else "_BLANK_"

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
                    elif hasattr(sym.cpp_type, 'name') and sym.cpp_type.name:
                        import re
                        # Map CppType name back to Fortran type
                        cn = sym.cpp_type.name
                        if cn in ('f2c_integer', 'int', 'long'): vtype = 'INTEGER'
                        elif cn in ('f2c_real', 'float'): vtype = 'REAL'
                        elif cn in ('f2c_double', 'double'): vtype = 'DOUBLE PRECISION'
                        elif cn in ('f2c_logical', 'bool'): vtype = 'LOGICAL'
                        elif cn.startswith('f2c_complex'): vtype = 'COMPLEX'
                        elif cn.startswith('char'): vtype = 'CHARACTER'
                        else: vtype = 'INTEGER'
                    else:
                        # Apply implicit typing: if first letter is I-N → INTEGER, else REAL
                        vtype = 'INTEGER' if vname and vname[0] in 'ijklmn' else 'REAL'
                    if sym.is_array:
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
                        # Apply implicit typing: I-N → INTEGER, others → REAL
                        vtype = 'INTEGER' if vname and vname[0] in 'ijklmn' else 'REAL'
                    mdims = vi.get("dimension", [])
                # Also merge parse-tree dimension info for COMMON members
                # (sym.is_array may be False if dimensions come from COMMON declaration only)
                parse_dims = vi.get("dimension", [])
                if parse_dims and not mdims:
                    mdims = parse_dims
                # Compute element size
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
            # Merge: use larger size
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
        if ftype in ("CHARACTER",):
            return 1
        return flags.int_width


# ═══════════════════════════════════════════════════════════════════
# FormatCollectorPass
# ═══════════════════════════════════════════════════════════════════

class FormatCollectorPass(Pass):
    """Collect FORMAT statement label → format string mappings.

    Populates ``ctx.format_labels`` with ``{label_int: format_string}``.
    """

    name = "format-collector"
    description = "Collect FORMAT label → format string mappings"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        format_labels: Dict[int, str] = {}

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                self._scan_unit(unit, format_labels)

        ctx.format_labels = format_labels
        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, result: Dict[int, str]):
        body = unit.get("body", [])
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") == "Format":
                label = stmt.get("label", 0)
                fmt_str = stmt.get("format_string", "")
                if label:
                    result[label] = fmt_str
        for child in unit.get("contains", []):
            self._scan_unit(child, result)


# ═══════════════════════════════════════════════════════════════════
# CrossFileMapPass
# ═══════════════════════════════════════════════════════════════════

class CrossFileMapPass(Pass):
    """Build function → defining file mapping for cross-file includes.

    Populates:
      - ``ctx.func_def_file``  — {func_name_lower: file_id}
      - ``ctx.file_id_to_header`` — {file_id: "stem.h"}
    """

    name = "cross-file-map"
    description = "Build function → file mapping for cross-file references"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        import os
        func_def_file: Dict[str, str] = {}
        file_id_to_header: Dict[str, str] = {}

        files = input_data.get("files", [])
        for finfo in files:
            fid = finfo.get("id", "")
            src_path = finfo.get("source_path", "")
            base = os.path.splitext(os.path.basename(src_path))[0]
            file_id_to_header[fid] = f"{base}.h"

            for unit in finfo.get("units", []):
                utype = unit.get("__type__", "")
                uname = unit.get("name", "")
                if utype in ("Program", "Subroutine", "Function", "Module") and uname:
                    func_def_file[uname.lower()] = fid
                for entry in unit.get("entries", []):
                    ename = entry.get("name", "").lower()
                    if ename:
                        func_def_file[ename] = fid
                for contained in unit.get("contains", []):
                    cname = contained.get("name", "").lower()
                    if cname:
                        func_def_file[cname] = fid

        ctx.func_def_file = func_def_file
        ctx.file_id_to_header = file_id_to_header
        return PassResult.success(input_data)


# ═══════════════════════════════════════════════════════════════════
# CharLenPass
# ═══════════════════════════════════════════════════════════════════

class CharLenPass(Pass):
    """Detect CHARACTER*(*) parameters for hidden length argument generation.

    Populates:
      - ``ctx.assumed_char_params`` — {func_name_lower: [param_index, ...]} (legacy)
      - ``ctx.global_symbols[name].is_assumed_char = True`` for each such param
      - ``HirParam.is_assumed_char = True`` on hir_units params
    """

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


# ═══════════════════════════════════════════════════════════════════
# CallArgCountPass
# ═══════════════════════════════════════════════════════════════════

class CallArgCountPass(Pass):
    """Count max actual arguments per callee at all CALL sites.

    Populates ``ctx.call_arg_counts`` with ``{callee_lower: max_args}``.
    Used to pad function definitions with extra void* params.
    """

    name = "call-arg-count"
    description = "Count max actual args per callee for void* padding"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        counts: Dict[str, int] = {}

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                self._scan_unit(unit, counts)

        ctx.call_arg_counts = counts
        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, result: Dict[str, int]):
        body = unit.get("body", [])
        self._scan_body(body, result)
        for child in unit.get("contains", []):
            self._scan_unit(child, result)

    def _scan_body(self, body: list, result: Dict[str, int]):
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") == "Call":
                callee = stmt.get("name", "").lower()
                nargs = len(stmt.get("args", []))
                # Include alternate return labels as extra void* params
                alt_returns = stmt.get("alternate_return_labels", [])
                nargs += len(alt_returns)
                if callee and (callee not in result or nargs > result[callee]):
                    result[callee] = nargs
            # Recurse into nested bodies
            for val in stmt.values():
                if isinstance(val, list):
                    self._scan_body(val, result)
                elif isinstance(val, dict) and "body" in val:
                    blist = val["body"]
                    if isinstance(blist, list):
                        self._scan_body(blist, result)
