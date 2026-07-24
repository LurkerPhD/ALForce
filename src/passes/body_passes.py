"""
Passes extracting analysis from transformer's body scanning.

- EquivAnalyzerPass:  collect EQUIVALENCE groups from all units
- BlockDataPass:     extract BlockData DATA initialization info
- TypeDeclPass:      collect type declarations per unit
"""

from __future__ import annotations
from typing import Dict, List, Any, Optional, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType,
)
from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
from src.ast_nodes import FortranType


# ═══════════════════════════════════════════════════════════════════
# EquivAnalyzerPass
# ═══════════════════════════════════════════════════════════════════

class EquivAnalyzerPass(Pass):
    """Scan all units for EQUIVALENCE statements, collect group data.

    Populates ``ctx.equiv_groups`` with:
        {(file_id, unit_name): [group, ...]}
    where each group is a list of member dicts from the AST.
    """

    name = "equiv-analyzer"
    description = "Collect EQUIVALENCE groups from all units"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        equiv_groups: Dict[tuple, List[list]] = {}

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            file_id = finfo.get("id", "")
            for unit in finfo.get("units", []):
                self._scan_unit(unit, file_id, equiv_groups)

        ctx.equiv_groups = equiv_groups
        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, file_id: str,
                    result: Dict[tuple, List[list]]):
        uname = unit.get("name", "implied")
        key = (file_id, uname)
        groups: List[list] = []

        body = unit.get("body", [])
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Equivalence":
                for group in stmt.get("groups", []):
                    if len(group) >= 2:
                        groups.append(group)

        if groups:
            result[key] = groups

        for child in unit.get("contains", []):
            self._scan_unit(child, file_id, result)


# ═══════════════════════════════════════════════════════════════════
# BlockDataPass
# ═══════════════════════════════════════════════════════════════════

class BlockDataPass(Pass):
    """Extract BlockData DATA initialization information.

    Populates ``ctx.blockdata_inits`` with:
        [(common_name, var_list, data_inits), ...]
    """

    name = "blockdata"
    description = "Extract BlockData DATA initialization info"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        blockdata_inits = []

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                if unit.get("__type__") != "BlockData":
                    continue
                body = unit.get("body", [])
                common_name = ""
                common_vars = []
                data_inits = {}

                for stmt in body:
                    if not isinstance(stmt, dict):
                        continue
                    if stmt.get("__type__") == "Declaration" and stmt.get("var_type") == "COMMON":
                        common_name = stmt.get("common_name", "")
                        for vi in stmt.get("variables", []):
                            vname = vi.get("name", "").lower()
                            vtype = vi.get("type", "INTEGER")
                            vdims = vi.get("dimension", [])
                            vkind = vi.get("kind", 0)
                            if vkind:
                                kind_map = {"INTEGER": {1: "*1", 2: "*2", 4: "", 8: "*8"},
                                            "REAL": {4: "", 8: "*8", 16: "*16"}}
                                suffix = kind_map.get(vtype, {}).get(vkind, "")
                                vtype = f"{vtype}{suffix}" if suffix else vtype
                            common_vars.append((vname, vtype, vdims))
                    elif stmt.get("__type__") == "DataStmt":
                        self._collect_data(stmt, data_inits)

                if data_inits and common_name:
                    blockdata_inits.append({
                        "common_name": common_name,
                        "vars": common_vars,
                        "inits": data_inits,
                    })

        ctx.blockdata_inits = blockdata_inits
        return PassResult.success(input_data)

    @staticmethod
    def _collect_data(stmt: dict, data_map: Dict[str, str]):
        targets = stmt.get("targets", [])
        values = stmt.get("values", [])
        if len(targets) == 1 and len(values) > 1:
            t = targets[0]
            if isinstance(t, dict):
                tname = t.get("name", "").lower()
                all_vals = []
                for v in values:
                    if isinstance(v, dict):
                        lit = v.get("value", str(v))
                        all_vals.append(str(lit) if not isinstance(lit, (list, tuple)) else "0")
                if tname and all_vals:
                    data_map[tname] = "{" + ", ".join(all_vals) + "}"
        else:
            for t, v in zip(targets, values):
                if isinstance(t, dict) and isinstance(v, dict):
                    tname = t.get("name", "").lower()
                    lit = v.get("value", str(v))
                    if tname:
                        data_map[tname] = str(lit) if not isinstance(lit, (list, tuple)) else "0"


# ═══════════════════════════════════════════════════════════════════
# TypeDeclPass
# ═══════════════════════════════════════════════════════════════════

class TypeDeclPass(Pass):
    """Collect explicit type declarations from all units.

    Populates ``ctx.type_decls`` with:
        {(file_id, unit_name): {var_name_lower: CppType}}
    """

    name = "type-decl"
    description = "Collect explicit type declarations per unit"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width)
        type_decls: Dict[tuple, Dict[str, CppType]] = {}

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            file_id = finfo.get("id", "")
            for unit in finfo.get("units", []):
                self._scan_unit(unit, file_id, type_decls, flags)

        ctx.type_decls = type_decls
        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, file_id: str,
                    result: Dict[tuple, Dict[str, CppType]],
                    flags: TypeMappingFlags):
        uname = unit.get("name", "implied")
        key = (file_id, uname)
        declared: Dict[str, CppType] = {}

        body = unit.get("body", [])
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") != "Declaration":
                continue
            self._collect_types(stmt, declared, flags)

        if declared:
            result[key] = declared

        for child in unit.get("contains", []):
            self._scan_unit(child, file_id, result, flags)

    @staticmethod
    def _collect_types(stmt: dict, declared: Dict[str, CppType],
                        flags: TypeMappingFlags):
        var_type = stmt.get("var_type", "")
        kind = stmt.get("kind", 0)
        length = stmt.get("length", 0)
        attributes = stmt.get("attributes", [])

        if var_type in ("PARAMETER", "IMPLICIT", "COMMON", "SAVE",
                         "EXTERNAL", "NAMELIST", ""):
            return

        for vi in stmt.get("variables", []):
            vname = vi.get("name", "").lower()
            if not vname:
                continue
            ft = vi.get("type", var_type)
            dims = vi.get("dimension", [])
            cl = vi.get("char_len", 0) or length

            if ft == "CHARACTER" and cl > 0:
                cpp_type = CppStringType(length=cl)
            elif ft == "CHARACTER":
                cpp_type = CppFundamentalType("char", 1)
            else:
                ft_obj = FortranType.from_decl(ft, kind, cl)
                cpp_type = fortran_to_cpp_type(ft_obj, flags)

            if dims:
                elem = cpp_type
                cpp_type = CppArrayType(
                    element_type=elem,
                    extents=[str(d[-1]) if isinstance(d, list) else str(d) for d in dims],
                )

            declared[vname] = cpp_type