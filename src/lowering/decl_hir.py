"""
HIR declaration lowering: HirDeclaration → CppVarDecl list.

Extracted from ``LowerToCppIRPass._lower_hir_decl`` and
``_build_implicit_decls``.
"""

from __future__ import annotations
from typing import Dict, List, Optional

from src.cpp_ir.nodes import CppStatement, CppVarDecl
from src.cpp_ir.cpp_types import CppFundamentalType, CppArrayType, CppNamedType
from src.lowering.expr_hir import LowerContext
from src.abi.mangle import safe_ident as _safe_ident
from src.passes.infrastructure import is_void_cpp_type


def build_implicit_decls(unit_implicit: set, hir_body: list,
                         body: List[CppStatement], ctx: LowerContext) -> List[CppStatement]:
    """Build CppVarDecls for implicit variables not yet declared.

    Uses ctx.global_symbols for type info (populated by ImplicitResolverPass).
    """
    from src.ast_nodes import FORTRAN_INTRINSIC_TO_C, INTRINSIC_NAMES

    gs = ctx.global_symbols
    cray_ptr_names = {
        sym.cray_pointer_name for sym in gs.values()
        if sym.is_cray_pointee and sym.cray_pointer_name
    }
    cray_pointee_names = {
        name for name, sym in gs.items()
        if sym.is_cray_pointee and sym.cray_pointer_name
    }

    body_var_names = {d.name.lower() for d in body if isinstance(d, CppVarDecl)}
    cray_ptr_decls: List[CppStatement] = []
    pointee_decls: List[CppStatement] = []
    other_decls: List[CppStatement] = []

    for vname in unit_implicit:
        if vname.upper() in FORTRAN_INTRINSIC_TO_C or vname.upper() in INTRINSIC_NAMES:
            continue
        if vname.lower() in ctx.all_unit_names:
            continue
        if vname.lower() in ctx.stmt_func_names or vname.lower() in body_var_names:
            continue

        gs_sym = gs.get(vname.lower())
        cpp_type = gs_sym.cpp_type if gs_sym else None
        if is_void_cpp_type(cpp_type):
            continue

        # Cray pointer variables must be declared before pointees (which
        # reference them after CrayPointerFixupPass rewrites their inits).
        if vname.lower() in cray_ptr_names:
            cpp_type = CppFundamentalType("f2c_i8", 8)
            cray_ptr_decls.append(CppVarDecl(
                name=_safe_ident(vname.lower()), type=cpp_type, init="{0}"))
            continue

        # Emit Cray pointee declarations after their pointer variables,
        # to avoid use-before-decl of the pointer in the generated init.
        if vname.lower() in cray_pointee_names:
            if isinstance(cpp_type, CppArrayType) and cpp_type.extents:
                # Array pointee — declared with type (emitter handles ctor init)
                pointee_decls.append(CppVarDecl(
                    name=_safe_ident(vname.lower()), type=cpp_type))
            else:
                # Scalar pointee — kept as CppVarDecl so CrayPointerFixupPass
                # can rewrite its init to dereference through the pointer.
                pointee_decls.append(CppVarDecl(
                    name=_safe_ident(vname.lower()), type=cpp_type, init="{0}"))
            continue

        use_as_array = False
        if gs_sym and gs_sym.is_array and gs_sym.dimensions:
            local_decl = any(
                hasattr(s, 'variables') and any(v.name.lower() == vname.lower() for v in s.variables)
                for s in hir_body)
            use_as_array = local_decl

        if use_as_array:
            if isinstance(cpp_type, CppArrayType):
                # Already wrapped by DeclResolutionPass — use as-is
                arr_type = cpp_type
            else:
                extents = [str(d.upper) if d.upper and d.upper > 0 else "0" for d in gs_sym.dimensions]
                arr_type = CppArrayType(
                    element_type=cpp_type or CppFundamentalType("f2c_integer", 4),
                    extents=extents)
            other_decls.append(CppVarDecl(name=_safe_ident(vname.lower()), type=arr_type))
        else:
            if isinstance(cpp_type, CppArrayType) and cpp_type.extents:
                # Array type without local declaration — use constructor init
                other_decls.append(CppVarDecl(name=_safe_ident(vname.lower()), type=cpp_type))
            else:
                other_decls.append(CppVarDecl(
                    name=_safe_ident(vname.lower()), type=cpp_type, init="{0}"))

    return cray_ptr_decls + pointee_decls + other_decls
