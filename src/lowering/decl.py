"""
Declaration lowering: Fortran declarations → CppIR variable declarations.

Extracted from ``FortranToCppTransformer._transform_declaration``.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any

from src.cpp_ir.nodes import (CppStatement, CppVarDecl, CppExprStmt,
                               CppCompound, CppIf)
from src.cpp_ir.cpp_types import CppFundamentalType, CppStringType, CppArrayType
from src.cpp_ir.expressions import CppRawExpr
from src.abi.mangle import safe_ident as _safe_ident
from src.lowering.expr import expr_str as _expr_str, transform_expr as _xform_expr


def transform_declaration(stmt: dict, declared_vars: dict,
                          symtab=None, int_width: int = 4,
                          contained_lambda_names=None) -> Optional[List[CppStatement]]:
    """Transform a Fortran Declaration statement into CppVarDecl(s).

    Args:
        stmt: Declaration dict from parser.
        declared_vars: Mutable dict {varname: CppType} updated in-place.
        symtab: SymbolTable for type lookups.
        int_width: Integer width in bytes (4 or 8).
        contained_lambda_names: Set of contained subprogram names.

    Returns:
        List of CppStatement, or None if declaration produces no code.
    """
    var_type = stmt.get("var_type", "")

    if var_type == "COMMON":
        return None

    kind = stmt.get("kind", 0)
    length = stmt.get("length", 0)
    variables = stmt.get("variables", [])
    attributes = stmt.get("attributes", [])
    is_save = "SAVE" in attributes

    if var_type in ("IMPLICIT", "EXTERNAL", "NAMELIST", "SAVE", ""):
        return None

    if var_type == "PARAMETER":
        return _decl_parameter(stmt, declared_vars, symtab, int_width)

    stmts = []
    for vi in variables:
        vname = vi.get("name", "").lower()
        sym = symtab.lookup(vname) if symtab else None
        if sym and (sym.is_parameter or sym.is_common):
            continue
        init_val = vi.get("initial_value", None)

        sym = symtab.lookup(vname) if symtab else None
        cpp_type = sym.cpp_type if (sym and sym.cpp_type) else CppFundamentalType("f2c_real", int_width)

        sym_save = sym.is_save if sym else False
        var_is_save = is_save or sym_save or (init_val is not None)

        init_str = None
        if init_val is not None:
            if isinstance(cpp_type, CppStringType) and isinstance(init_val, dict) and init_val.get("lit_type") == "HOLLERITH":
                raw = str(init_val.get("value", ""))
                import re
                m = re.match(r'(\d+)[Hh](.*)', raw)
                if m:
                    text = m.group(2)
                    init_str = f'"{text}"'
                else:
                    init_str = f'"{raw}"'
            else:
                e = _xform_expr(init_val, symtab, contained_lambda_names)
                init_str = e.render() if e is not None else "{}"

        safe_name = _safe_ident(vname)
        is_array_type = isinstance(cpp_type, CppArrayType)

        if init_str is not None and is_array_type:
            stmts.append(CppVarDecl(name=safe_name, type=cpp_type, init=None, is_static=var_is_save))
            if var_is_save:
                guard_var = f"_f2c_init_{safe_name}"
                guard_decl = CppVarDecl(name=guard_var, type=CppFundamentalType("bool", 1), init="false", is_static=True)
                assign_stmt = CppExprStmt(expr_obj=CppRawExpr(text=f"{safe_name} = {init_str}"))
                guard_if = CppIf(cond_obj=CppRawExpr(text=f"!{guard_var}"), then_body=[assign_stmt])
                guard_set = CppExprStmt(expr_obj=CppRawExpr(text=f"{guard_var} = true"))
                stmts.append(CppCompound(stmts=[guard_decl, guard_if, guard_set]))
            else:
                stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=f"{safe_name} = {init_str}")))
        else:
            stmts.append(CppVarDecl(name=safe_name, type=cpp_type, init=init_str, is_static=var_is_save))

        declared_vars[vname.lower()] = cpp_type

    return stmts if stmts else None


def _decl_parameter(stmt: dict, declared_vars: dict,
                    symtab=None, int_width: int = 4) -> Optional[List[CppStatement]]:
    """Emit PARAMETER constants as static constexpr C++ variables."""
    stmts = []
    for vi in stmt.get("variables", []):
        vname = vi.get("name", "").lower()
        init_val = vi.get("initial_value", None)
        init_str = None
        if init_val is not None:
            e = _xform_expr(init_val, symtab)
            init_str = e.render() if e else _expr_str(init_val, symtab)
        if init_str:
            sym = symtab.lookup(vname) if symtab else None
            cpp_type = sym.cpp_type if (sym and sym.cpp_type) else CppFundamentalType("f2c_integer", int_width)
            if cpp_type is None:
                cpp_type = CppFundamentalType("f2c_integer", int_width)
            stmts.append(CppVarDecl(
                name=_safe_ident(vname),
                type=cpp_type,
                init=init_str,
                is_const=True,
                is_static=True,
            ))
            declared_vars[vname] = cpp_type
    return stmts if stmts else None
