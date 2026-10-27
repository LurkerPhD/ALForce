"""
HIR declaration lowering: HirDeclaration → CppVarDecl list.

Extracted from ``LowerToCppIRPass._lower_hir_decl`` and
``_build_implicit_decls``.
"""

from __future__ import annotations

import dataclasses
from typing import Dict, List, Optional, Tuple

from src.cpp_ir.nodes import CppStatement, CppVarDecl
from src.cpp_ir.cpp_types import CppFundamentalType, CppArrayType
from src.lowering.expr_hir import LowerContext
from src.hir.nodes import HirSymbol
from src.cpp_ir.cpp_types import CppType
from src.hir.dim_expr import (
    dim_bound_to_str, cpp_name_of, is_param_array, constant_extent,
)
from src.abi.mangle import safe_ident as _safe_ident
from src.cpp_ir.cpp_types import is_void_cpp_type
from src.abi.names import F2C_INTEGER_CTOR
from src.type_mapping import int_type_name


def _should_skip_implicit_decl(vname: str, ctx: LowerContext) -> bool:
    """True when *vname* must NOT get an implicit CppVarDecl."""
    from src.intrinsics import FORTRAN_INTRINSIC_TO_C, INTRINSIC_NAMES
    gs = ctx.global_symbols
    # PARAMETER constants are program-unit scoped: only THIS unit's own
    # symbol being a PARAMETER skips the local decl (the reference resolves
    # to the file-scope PARAMETER global).  A same-named implicit variable
    # in another unit must get its own declaration — the project-wide
    # param_globals name set is NOT the authority (PARAMETER does not leak
    # across units; gap_parameter_global_conflict).
    _cur = gs.lookup_current(vname.lower()) if gs else None
    if _cur is not None and _cur.is_parameter:
        return True
    if vname.upper() in FORTRAN_INTRINSIC_TO_C or vname.upper() in INTRINSIC_NAMES:
        # Intrinsic name collision: declare only if DeclResolutionPass
        # assigned a cpp_name (a real variable, not an intrinsic reference).
        gs_sym = gs.get(vname.lower())
        if not (gs_sym and gs_sym.cpp_name):
            return True
    if gs.is_procedure(vname.lower()):
        _cur = gs.lookup_current(vname.lower()) if gs else None
        if not (_cur is not None and _cur.used_as_variable):
            return True
    # Statement functions lower to lambdas, never implicit CppVarDecls.  The
    # role is unit-scoped (StatementFunctionPass): only the defining unit's
    # scope symbol carries is_stmt_func, so a same-named variable in another
    # unit is still declared normally.
    _sf_cur = gs.lookup_current(vname.lower())
    if _sf_cur is not None and getattr(_sf_cur, 'is_stmt_func', False):
        return True
    return False


def _implicit_var_cpp_type(vname: str, gs_sym: Optional[HirSymbol],
                           cray_pointee_names: set) -> Optional[CppType]:
    """Resolve an implicit variable's CppType from the scoped table.

    Cray pointee view types are computed per-unit by DeclResolutionPass from
    the POINTER statement dims (element type only), so they must not be
    overridden by the scoped table's type — otherwise array pointees
    (pointer(p, arr(3))) would be scalars.
    """
    if vname.lower() in cray_pointee_names and gs_sym \
            and gs_sym.cpp_type is not None:
        return gs_sym.cpp_type
    return gs_sym.cpp_type if gs_sym else None


def _implicit_decl_for(vname: str, gs_sym: Optional[HirSymbol],
                       cpp_type: Optional[CppType], cray_ptr_names: set,
                       cray_pointee_names: set,
                       ctx: LowerContext) -> Tuple[str, CppVarDecl]:
    """Build one implicit var's CppVarDecl; returns ``(bucket, decl)``."""
    safe_name = gs_sym.cpp_name if gs_sym and gs_sym.cpp_name \
        else _safe_ident(vname.lower())
    if vname.lower() in cray_ptr_names:
        return ("cray_ptr", CppVarDecl(
            name=safe_name, type=CppFundamentalType(int_type_name(8), 8), init="{0}"))
    if vname.lower() in cray_pointee_names:
        if isinstance(cpp_type, CppArrayType) and cpp_type.extents:
            return ("pointee", CppVarDecl(name=safe_name, type=cpp_type))
        return ("pointee", CppVarDecl(
            name=safe_name, type=_declared_or_default(cpp_type, ctx),
            init="{0}"))
    use_as_array = bool(gs_sym and gs_sym.is_array and gs_sym.dimensions)
    if use_as_array:
        assert gs_sym is not None  # use_as_array was derived from gs_sym
        if isinstance(cpp_type, CppArrayType):
            arr_type = cpp_type
        else:
            # A bound's COMPONENT CHAIN needs the same authorities the
            # declaration passes use: ``a%b%c`` is rendered by
            # ``dim_bound_to_str``, whose member case reads the SYMBOL TABLE
            # (is the base polymorphic? — a descriptor reach is owed) and the
            # struct-member tables (which link of the chain is a component of
            # which type, so an inner POINTER hop becomes ``a->b.c``).
            # Passing only the two name predicates starved both, and the
            # chain emitted flat member access against a ``scalar_ptr``
            # (measured: gap_dg_generic_24's
            # ``integer :: neigh(ele_n%numbering%boundaries)``).
            from src.hir.bindings import (
                build_struct_member_types as _bsm)
            _struct_members = _bsm(ctx)
            extents = []
            for d in gs_sym.dimensions:
                lb = d.lower if d.lower is not None else 1
                _const = constant_extent(d)
                if _const is not None:
                    extents.append(str(_const))
                elif d.upper_expr is not None:
                    up = dim_bound_to_str(
                        d.upper_expr,
                        lambda n: cpp_name_of(ctx.global_symbols, n),
                        lambda n: is_param_array(ctx.global_symbols, n),
                        None,
                        ctx.global_symbols.get,
                        None, _struct_members) or "0"
                    extents.append(up if lb == 1 else f"({up})-({lb})+1")
                elif d.dim_expr:
                    extents.append(d.dim_expr
                                   if lb == 1 else f"({d.dim_expr})-({lb})+1")
                else:
                    extents.append("0")
            arr_type = CppArrayType(
                element_type=_declared_or_default(cpp_type, ctx),
                extents=extents)
        return ("other", CppVarDecl(name=safe_name, type=arr_type))
    if isinstance(cpp_type, CppArrayType) and cpp_type.extents:
        return ("other", CppVarDecl(name=safe_name, type=cpp_type))
    return ("other", CppVarDecl(
        name=safe_name, type=_declared_or_default(cpp_type, ctx),
        init="{0}"))


def _declared_or_default(cpp_type: Optional[CppType],
                         ctx: LowerContext) -> CppType:
    """The declared type, or the file's INTEGER default when there is none.

    The caller filters ``void`` through ``is_void_cpp_type`` before reaching
    here (``is_void_cpp_type(None)`` is True), so an absent type means the
    symbol carried no declared type at all — Fortran's implicit INTEGER.
    A ``CppVarDecl`` cannot hold ``None``: the emitter renders the type with
    ``type_to_string``, which refuses rather than inventing a fallback.
    """
    if cpp_type is None:
        return CppFundamentalType(F2C_INTEGER_CTOR, ctx.int_width)
    return cpp_type


def _cray_extra_ptr_decls(cray_ptr_names: set, ctx: LowerContext,
                          body_var_names: set,
                          cray_ptr_decls: List[CppStatement]) -> None:
    """Declare Cray pointers absent from unit_implicit but active here.

    With IMPLICIT NONE, Cray pointer variables (introduced via PointerStmt)
    are not in unit_implicit but still need declarations.  Add those whose
    pointee is active in the current unit.
    """
    gs = ctx.global_symbols
    # Project-wide pointer → pointees map, precomputed once by
    # CrayPointerResolverPass (scanning gs.items() here would rebuild the
    # merged view once per unit — O(total symbols) per file).
    #
    # …and its PER-UNIT half, which is the one this question is actually
    # about.  ``pointer (p, x)`` introduces ``x`` into the unit that wrote the
    # statement (R853), so "this unit has a pointee of *ptr_name*" is a fact
    # about the DECLARING unit — not about whether the name happens to carry a
    # symbol in the current unit's scope.  The old test
    # (``pointees & all_unit_vars``) was a name coincidence: a pointee
    # declared only by a bare ``EXTERNAL`` registers in the GLOBAL scope, so it
    # was missing from the unit scope while a pointee declared
    # ``integer, external ::`` was present, and one unit's two pointers got
    # opposite answers (measured: gap_dg_cray_pointers_7's ``subptr``,
    # "was not declared in this scope", beside a correctly declared
    # ``fnptr``).
    ptr_to_pointees: Dict[str, set] = ctx.cray_ptr_to_pointees
    by_unit: Dict[tuple, set] = getattr(ctx, 'cray_ptr_to_pointees_by_unit', None) or {}
    scope_var_names = set(gs.current_scope_keys()) if gs else set()
    all_unit_vars = scope_var_names | body_var_names
    for ptr_name in sorted(cray_ptr_names):
        if gs.is_dummy_param(ptr_name):
            continue  # params get void* deref, not local decl
        ptr_lower = ptr_name.lower()
        safe_name = _safe_ident(ptr_lower)
        if safe_name in body_var_names or ptr_lower in body_var_names:
            continue  # already declared
        _key = ((ctx.unit_name or "").lower(), ptr_lower)
        if _key in by_unit:
            # The declaring unit itself: its POINTER statement is the
            # authority, whatever the pointee's own declaration looks like.
            cray_ptr_decls.append(CppVarDecl(
                name=safe_name, type=CppFundamentalType(int_type_name(8), 8),
                init="{0}"))
        elif ptr_to_pointees.get(ptr_lower, set()) & all_unit_vars:
            # A unit that did not write the POINTER statement but can SEE the
            # pointee (a CONTAINS child, a module consumer): the name test is
            # the only evidence available there, and it is what this path
            # always used.
            cray_ptr_decls.append(CppVarDecl(
                name=safe_name, type=CppFundamentalType(int_type_name(8), 8),
                init="{0}"))


def _cray_extra_pointee_decls(ctx: LowerContext,
                              body_var_names: set,
                              pointee_decls: List[CppStatement]) -> None:
    """Declare this unit's Cray POINTEES that no other path declares.

    A pointee introduced ONLY by its POINTER statement (``pointer (p, x(3))``
    with no type declaration for ``x``) is not an implicit variable: it never
    appears in ``unit_implicit``, so the loop above never visits it.  The
    symbol has everything the declaration needs by now — the resolver
    annotated it and ``DeclResolutionPass`` wrapped it as the array view the
    ``set_ptr`` fixup binds — so it is emitted here from the declaration
    itself.

    Only the DECLARING unit emits it.  ``pointer (p, x)`` introduces ``x``
    into the unit that wrote the statement (F2018 R853-854, 19.4); another
    unit sees the pointee through its own POINTER statement (which this
    function then handles there) or through USE association (where the
    module's declaration is the one that applies).
    """
    from src.cpp_ir.cpp_types import is_void_cpp_type
    gs = ctx.global_symbols
    by_unit: Dict[tuple, set] = (getattr(ctx, 'cray_ptr_to_pointees_by_unit',
                                         None) or {})
    unit_key = (ctx.unit_name or "").lower()
    out: List[CppStatement] = []
    for (_u, _ptr), ptees in sorted(by_unit.items()):
        if _u != unit_key:
            continue
        for pname in sorted(ptees):
            sym = gs.lookup_current(pname) or gs.get(pname)
            if sym is None or not getattr(sym, 'is_cray_pointee', False):
                continue
            ctype = getattr(sym, 'cpp_type', None)
            if ctype is None or is_void_cpp_type(ctype):
                continue
            safe_name = _safe_ident(pname)
            if safe_name in body_var_names or pname in body_var_names:
                continue
            out.append(CppVarDecl(name=safe_name, type=ctype, init="{0}"))
    pointee_decls.extend(out)


def build_implicit_decls(unit_implicit: set,
                         body: List[CppStatement], ctx: LowerContext) -> List[CppStatement]:
    """Build CppVarDecls for implicit variables not yet declared.

    Uses ctx.global_symbols for type info (populated by ImplicitResolverPass).
    """
    gs = ctx.global_symbols
    # Precomputed project-wide by CrayPointerResolverPass — the sets are the
    # same every unit, so re-deriving them from the merged view per call was
    # O(total symbols) per file (quadratic over a large project).
    cray_ptr_names = ctx.cray_pointer_names
    cray_pointee_names = ctx.cray_pointee_names

    body_var_names = {d.name.lower() for d in body if isinstance(d, CppVarDecl)}
    cray_ptr_decls: List[CppStatement] = []
    pointee_decls: List[CppStatement] = []
    other_decls: List[CppStatement] = []

    for vname in unit_implicit:
        if _should_skip_implicit_decl(vname, ctx):
            continue

        gs_sym = gs.get(vname.lower())
        cpp_type = _implicit_var_cpp_type(vname, gs_sym, cray_pointee_names)
        if is_void_cpp_type(cpp_type):
            continue

        bucket, decl = _implicit_decl_for(
            vname, gs_sym, cpp_type, cray_ptr_names, cray_pointee_names, ctx)
        {"cray_ptr": cray_ptr_decls,
         "pointee": pointee_decls,
         "other": other_decls}[bucket].append(decl)

    _cray_extra_ptr_decls(cray_ptr_names, ctx, body_var_names, cray_ptr_decls)
    _cray_extra_pointee_decls(ctx, body_var_names, pointee_decls)

    return cray_ptr_decls + pointee_decls + other_decls
