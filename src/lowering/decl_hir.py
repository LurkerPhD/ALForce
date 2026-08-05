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
from src.cpp_ir.cpp_types import is_void_cpp_type


def build_implicit_decls(unit_implicit: set,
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

    # PARAMETER globals are emitted as file-scope variables — skip local decls
    param_global_names = {p[0] for p in ctx.param_globals}

    body_var_names = {d.name.lower() for d in body if isinstance(d, CppVarDecl)}
    cray_ptr_decls: List[CppStatement] = []
    pointee_decls: List[CppStatement] = []
    other_decls: List[CppStatement] = []

    for vname in unit_implicit:
        # Skip PARAMETER globals (emitted as file-scope globals)
        if vname.lower() in param_global_names:
            continue
        if vname.upper() in FORTRAN_INTRINSIC_TO_C or vname.upper() in INTRINSIC_NAMES:
            # Intrinsic name collision. Declare it only if DeclResolutionPass
            # assigned a cpp_name (meaning this is a real Fortran variable,
            # not an intrinsic function reference). Use the renamed name.
            gs_sym = gs.get(vname.lower())
            if not (gs_sym and gs_sym.cpp_name):
                continue
        if ctx.global_symbols.is_procedure(vname.lower()):
            _cur = ctx.global_symbols.lookup_current(vname.lower()) if ctx.global_symbols else None
            if not (_cur is not None and _cur.used_as_variable):
                continue
        # Statement function names must not get an implicit CppVarDecl (they
        # are lowered to lambdas).  The role is unit-scoped (see
        # StatementFunctionPass): only the DEFINING unit's scope symbol
        # carries is_stmt_func, so a same-named variable in another unit is
        # still declared normally.
        _sf_cur = gs.lookup_current(vname.lower())
        if _sf_cur is not None and getattr(_sf_cur, 'is_stmt_func', False):
            continue

        gs_sym = gs.get(vname.lower())
        # Type comes from the scoped table: this unit's own declaration —
        # ImplicitResolverPass resolved implicit types onto the current unit's
        # scope symbols, so a same-named variable elsewhere never leaks in.
        # Cray pointee view types are computed per-unit by DeclResolutionPass
        # from the POINTER statement dims (element type only, not the array
        # shape), so they must not be overridden by the scoped table's type —
        # otherwise array pointees (pointer(p, arr(3))) would be scalars.
        if vname.lower() in cray_pointee_names and gs_sym and gs_sym.cpp_type is not None:
            cpp_type = gs_sym.cpp_type
        else:
            cpp_type = gs_sym.cpp_type if gs_sym else None
        if is_void_cpp_type(cpp_type):
            continue

        # Use cpp_name from DeclResolutionPass when available (handles intrinsic
        # name collisions like INDEX → index_), fall back to safe_ident for
        # C++ keyword safety.
        safe_name = gs_sym.cpp_name if gs_sym and gs_sym.cpp_name else _safe_ident(vname.lower())

        # Cray pointer variables must be declared before pointees (which
        # reference them after CrayPointerFixupPass rewrites their inits).
        if vname.lower() in cray_ptr_names:
            cpp_type = CppFundamentalType("f2c_i8", 8)
            cray_ptr_decls.append(CppVarDecl(
                name=safe_name, type=cpp_type, init="{0}"))
            continue

        # Emit Cray pointee declarations after their pointer variables,
        # to avoid use-before-decl of the pointer in the generated init.
        if vname.lower() in cray_pointee_names:
            if isinstance(cpp_type, CppArrayType) and cpp_type.extents:
                # Array pointee — declared with type (emitter handles ctor init)
                pointee_decls.append(CppVarDecl(
                    name=safe_name, type=cpp_type))
            else:
                # Scalar pointee — kept as CppVarDecl so CrayPointerFixupPass
                # can rewrite its init to dereference through the pointer.
                pointee_decls.append(CppVarDecl(
                    name=safe_name, type=cpp_type, init="{0}"))
            continue

        use_as_array = False
        arr_dimensions = []
        # Array-ness comes from the scoped table: the current unit's scope
        # symbol already reflects this unit's DIMENSION/type declarations
        # (and implicit scalars are typed there by ImplicitResolverPass), so
        # no HIR re-scan is needed.
        use_as_array = bool(gs_sym and gs_sym.is_array and gs_sym.dimensions)
        arr_dimensions = gs_sym.dimensions if use_as_array else []

        if use_as_array:
            if isinstance(cpp_type, CppArrayType):
                arr_type = cpp_type
            else:
                extents = [str(d.upper) if d.upper and d.upper > 0 else (d.dim_expr if d.dim_expr else "0") for d in arr_dimensions]
                arr_type = CppArrayType(
                    element_type=cpp_type or CppFundamentalType("f2c_integer", ctx.int_width),
                    extents=extents)
            other_decls.append(CppVarDecl(name=safe_name, type=arr_type))
        else:
            if isinstance(cpp_type, CppArrayType) and cpp_type.extents:
                # Array type without local declaration — use constructor init
                other_decls.append(CppVarDecl(name=safe_name, type=cpp_type))
            else:
                other_decls.append(CppVarDecl(
                    name=safe_name, type=cpp_type, init="{0}"))

    # ── Cray pointer declarations not in unit_implicit ──
    # With IMPLICIT NONE, Cray pointer variables (introduced via PointerStmt)
    # are not in unit_implicit but still need declarations.  Add those whose
    # pointee is active in the current unit (the pointee may have moved into
    # this subroutine via INTERFACE or cross-file resolution, and the fixup
    # pass will rewrite the pointee to dereference through the pointer).
    if cray_ptr_names:
        # Build pointer → [pointees] reverse map from global_symbols
        ptr_to_pointees: Dict[str, set] = {}
        for name, sym in gs.items():
            if sym.is_cray_pointee and sym.cray_pointer_name:
                pn = sym.cray_pointer_name.lower()
                ptr_to_pointees.setdefault(pn, set()).add(name.lower())

        # Names active in this unit come from the scoped symbol table (the
        # unit's scope holds its declarations + implicit variables) plus the
        # CppVarDecls already emitted into the body.  No HIR re-scan.
        scope_var_names = set(ctx.global_symbols.current_scope_keys()) if ctx.global_symbols else set()
        all_unit_vars = scope_var_names | body_var_names
        for ptr_name in sorted(cray_ptr_names):
            if ctx.global_symbols.is_dummy_param(ptr_name):
                continue  # params get void* deref, not local decl
            ptr_lower = ptr_name.lower()
            safe_name = _safe_ident(ptr_lower)
            if safe_name in body_var_names or ptr_lower in body_var_names:
                continue  # already declared
            # Declare pointer if any of its pointees is in this unit
            pointees = ptr_to_pointees.get(ptr_lower, set())
            if pointees & all_unit_vars:
                cray_ptr_decls.append(CppVarDecl(
                    name=safe_name, type=CppFundamentalType("f2c_i8", 8), init="{0}"))

    return cray_ptr_decls + pointee_decls + other_decls
