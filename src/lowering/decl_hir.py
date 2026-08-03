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
        if vname.lower() in ctx.all_unit_names and vname.lower() not in ctx.shadowed_vars:
            continue
        if vname.lower() in ctx.stmt_func_names:
            continue

        gs_sym = gs.get(vname.lower())
        # Prefer the per-unit implicit type (from ImplicitResolverPass):
        # global_symbols is a flat table shared across all units, so a
        # same-named array in another unit (e.g. BASGLB's REAL T(9)) can
        # contaminate this unit's implicit scalar (e.g. MAIN's T from a
        # column-72 truncated TO(3,3)).  The per-unit type is correct for
        # this unit.
        per_unit_type = (unit_implicit.get(vname.lower())
                         if isinstance(unit_implicit, dict) else None)
        # Cray pointee view types are computed per-unit by DeclResolutionPass
        # from the POINTER statement dims.  The per-unit implicit type only
        # knows the element type (e.g. f2c_real), not the array shape, so it
        # must not override the resolved view type — otherwise array pointees
        # (pointer(p, arr(3))) would be declared as scalars.
        if vname.lower() in cray_pointee_names and gs_sym and gs_sym.cpp_type is not None:
            cpp_type = gs_sym.cpp_type
        else:
            cpp_type = (per_unit_type if per_unit_type is not None
                        else (gs_sym.cpp_type if gs_sym else None))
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
        if gs_sym and gs_sym.is_array and gs_sym.dimensions:
            local_decl = any(
                hasattr(s, 'variables') and any(v.name.lower() == vname.lower() for v in s.variables)
                for s in hir_body)
            use_as_array = local_decl
            if use_as_array:
                arr_dimensions = gs_sym.dimensions
        if not use_as_array:
            # Check HIR body for DIMENSION-only declarations — per-unit array
            # info that may not be reflected in the global symbol (due to the
            # flat global symbol table sharing across all program units).
            from src.hir.nodes import HirDeclaration as _HirDecl
            for s in hir_body:
                if isinstance(s, _HirDecl) and s.var_type == "DIMENSION":
                    for v in s.variables:
                        if v.name.lower() == vname.lower() and v.is_array and v.dimensions:
                            use_as_array = True
                            arr_dimensions = v.dimensions
                            break
                if use_as_array:
                    break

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

        hir_var_names = _collect_hir_var_names(hir_body)
        implicit_var_names = set(unit_implicit)  # dict → set of keys
        all_unit_vars = implicit_var_names | hir_var_names | body_var_names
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


def _collect_hir_var_names(body: list) -> set:
    """Recursively collect all variable names referenced in an HIR body.

    Used by build_implicit_decls to determine which Cray pointer variables
    are in scope for the current unit.
    """
    from src.hir.nodes import HirDeclaration as _HirD
    from src.hir.nodes import HirCall as _HirCall
    from src.hir.nodes import HirIoStmt as _HirIo

    names = set()
    for stmt in body:
        # Direct name attributes
        for attr in ('name', 'target_name', 'var_name', 'label_variable'):
            val = getattr(stmt, attr, None)
            if isinstance(val, str) and val:
                names.add(val.lower())
        # HirDeclaration variables
        if isinstance(stmt, _HirD) and hasattr(stmt, 'variables'):
            for v in stmt.variables:
                if hasattr(v, 'name') and v.name:
                    names.add(v.name.lower())
        # HirCall args
        if isinstance(stmt, _HirCall) and hasattr(stmt, 'args'):
            for a in stmt.args:
                if hasattr(a, 'name') and a.name:
                    names.add(a.name.lower())
        # HirIoStmt io_list
        if isinstance(stmt, _HirIo) and hasattr(stmt, 'io_list'):
            for item in stmt.io_list:
                if isinstance(item, str):
                    names.add(item.lower())
                elif hasattr(item, 'name') and item.name:
                    names.add(item.name.lower())
        # HirExpression (embedded objects)
        for attr in ('expr', 'var', 'dest', 'source', 'target'):
            child = getattr(stmt, attr, None)
            if child is not None:
                _collect_hir_expr_names(child, names)
        # Recurse into sub-blocks (compound statements)
        for attr in ('body', 'then_body', 'else_body', 'elseif_bodies'):
            block = getattr(stmt, attr, None)
            if block:
                sub = _collect_hir_var_names(block)
                names.update(sub)
    return names


def _collect_hir_expr_names(expr, names: set):
    """Recursively collect variable names from an HIR expression tree."""
    if expr is None:
        return
    # Base: named expression
    name = getattr(expr, 'name', None)
    if isinstance(name, str) and name:
        names.add(name.lower())
    # BinaryOp: left + right
    left = getattr(expr, 'left', None)
    if left is not None:
        _collect_hir_expr_names(left, names)
    right = getattr(expr, 'right', None)
    if right is not None:
        _collect_hir_expr_names(right, names)
    # UnaryOp: operand
    operand = getattr(expr, 'operand', None)
    if operand is not None:
        _collect_hir_expr_names(operand, names)
    # ArrayRef: base + indices
    base = getattr(expr, 'base', None)
    if base is not None:
        _collect_hir_expr_names(base, names)
    for idx in getattr(expr, 'indices', []):
        _collect_hir_expr_names(idx, names)
    # FunctionCall: args
    for arg in getattr(expr, 'args', []):
        _collect_hir_expr_names(arg, names)
    # DataRef / MemberAccess chain
    inner = getattr(expr, 'inner', None)
    if inner is not None:
        _collect_hir_expr_names(inner, names)
    target = getattr(expr, 'target', None)
    if target is not None:
        _collect_hir_expr_names(target, names)
