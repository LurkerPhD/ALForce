"""
TypeDeclPass — collect explicit type declarations per unit.

Populates ``ctx.type_decls``: {(file_id, unit_name): {var_name_lower: CppType}}
"""

from __future__ import annotations
from typing import Dict

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType,
)
from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
from src.ast_nodes import FortranType


class TypeDeclPass(Pass):
    """Collect explicit type declarations from all units."""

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
