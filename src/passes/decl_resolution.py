"""
Declaration resolution pass.

Combines outputs of SymbolCollectorPass, TypeDeclPass, and ImplicitResolverPass
to write fully-resolved cpp_type, cpp_name, and init_value_str onto every
HirSymbol in ctx.global_symbols.

After this pass, _lower_hir_decl becomes a trivial CppVarDecl emitter.
"""

from __future__ import annotations
from typing import Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.symbol_table import ScopedSymbolTable
from src.cpp_ir.cpp_types import (
    is_void_cpp_type,
    CppFundamentalType, CppArrayType,
    CppTemplateType, KIND_PTR_ARRAY, KIND_SCALAR_PTR,
)
from src.abi.mangle import safe_ident
from src.abi.names import F2C_INTEGER_CTOR
from src.hir.dim_expr import (
    dim_bound_to_str, array_layout, is_param_array,
)
from src.hir.nodes import HirSymbol
from src.type_mapping import ptr_array_type_name, scalar_ptr_type_name

# ── Inline-storage policy for body-local fixed-size arrays ──────────
#
# A Fortran local with a compile-time extent is stack storage, but the
# conversion emitted an owning ``f2c::arr`` (heap), so a subroutine called
# from a hot loop paid a malloc/free pair per call.  Measured on
# ``tests/perf/perf_small_local_arr.f`` (the MYSTRAN ``cloop``/``cdcomp``
# idiom): three allocations per call in the loop, and the allocator at 8.6%
# of cycles on the C++ side against 3.2% for pure Fortran — the numeric
# kernels there are at parity, so the cost is mechanism, not codegen
# quality.  With the locals inline the fixture runs 6.9ms → 1.5ms against
# gfortran's 1.0ms.
#
# ``f2c::fixed_arr<T, N>`` (src/runtime/array_v2.h) stores its elements
# inline behind a compile-time base.  The policy below is deliberately the
# INTERSECTION of "definitely stack storage in Fortran" and "expressible
# with fixed_arr's surface":
#
#   - not a dummy argument — the caller owns a dummy's storage;
#   - no storage-sharing attribute (COMMON / EQUIVALENCE / TARGET) — those
#     alias storage this unit does not own;
#   - no dynamic or persistent storage class (ALLOCATABLE / POINTER / SAVE)
#     — SAVE already has its own file-scope path, the rest need heap;
#   - rank 1, exactly one compile-time positive integer extent, standard
#     lower bound 1 — fixed_arr's ``operator()`` is 1-D and its ``_lb``
#     stays 1, so no ``set_lbound`` call is ever required;
#   - small (``_INLINE_STORAGE_MAX_BYTES``) — Fortran puts these on the
#     stack too, but the generated frame must not grow without bound;
#   - fundamental element type — a CHARACTER or derived-type element needs
#     per-element construction/assignment fixed_arr does not do.
#
# Everything else keeps the owning container.  This is a one-way decision:
# a use site that needs an ``f2c::arr`` API fixed_arr lacks (``slice`` /
# ``set_lbound`` / ``resize`` / the rank-2 ``operator()``) is a COMPILE
# error, not silent wrongness, so the residual risk of relaxing this policy
# is a build failure the gate catches — never a wrong answer.
_INLINE_STORAGE_MAX_BYTES = 4096


def _may_use_inline_storage(sym: HirSymbol) -> bool:
    """Whether *sym*'s array declaration may use ``f2c::fixed_arr`` storage.

    See the policy comment above for the rationale of each clause; every
    clause is a rejection, so a newly added storage-sharing attribute that
    is not listed here fails safe (owning container) rather than unsafe.
    """
    # Only body-local owned arrays.  ``is_parameter`` is a named constant
    # (no storage at all) and a dummy's storage belongs to the caller.
    if sym.is_dummy or sym.is_parameter:
        return False
    if sym.is_common or sym.is_equivalence or sym.is_f90_target:
        return False
    if sym.is_allocatable or sym.is_f90_pointer or sym.is_cray_pointee:
        return False
    if sym.is_save:
        return False
    if not sym.is_array or len(sym.dimensions) != 1:
        return False

    ct = sym.cpp_type
    if not isinstance(ct, CppArrayType):
        return False
    # Views and raw C buffers carry externally-owned or already-lowered
    # storage; assumed-shape/size have no compile-time extent at all.
    if ct.is_assumed_size or ct.is_assumed_shape or ct.is_c_array:
        return False
    if ct.view_base or len(ct.extents) != 1:
        return False
    if any(lb != "1" for lb in (ct.lower_bounds or [])):
        return False
    extent = ct.extents[0].strip()
    # Only a plain integer literal.  A computed extent renders as an
    # expression ("(10)-(1)+1", "n"), which fixed_arr's int N cannot take.
    if not extent.isdigit():
        return False
    n = int(extent)
    elem = ct.element_type
    if not isinstance(elem, CppFundamentalType) or elem.size <= 0:
        return False
    return 0 < n and n * elem.size <= _INLINE_STORAGE_MAX_BYTES


def _resolve_dim_expr(dim_expr: str, gs: ScopedSymbolTable) -> str:
    """Resolve a symbolic dimension expression through global_symbols cpp_name.

    Fortran variables that collide with intrinsic names (e.g. ``dim``, ``size``)
    have ``cpp_name`` with a trailing ``_``.  Dimension extents must use the
    resolved name so declarations and references are consistent.
    """
    if not dim_expr or dim_expr in ("*", ":"):
        return dim_expr
    sym = gs.get(dim_expr.lower())
    return sym.cpp_name if (sym and sym.cpp_name) else dim_expr



class DeclResolutionPass(Pass):
    """Resolve all declarations: write final cpp_type, cpp_name, init_value_str
    onto HirSymbols in ctx.global_symbols.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (side effect: ctx.global_symbols updated)
    """

    name = "decl-resolution"
    description = "Resolve Fortran declarations → HirSymbol.cpp_type + cpp_name + init_value_str"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "type_decls", "implicit_types",
                          "module_vars"}
    produces: Set[str] = {"global_symbols", "module_vars"}

    def _merge_type_decls(self, gs: ScopedSymbolTable, type_decls: dict) -> None:
        """Merge TypeDeclPass outputs into each scope's HirSymbol."""
        # ── Merge type_decls into HirSymbol ──
        for (file_id, uname), decls in type_decls.items():
            gs.set_current_unit(uname)
            for vname, cpp_type in decls.items():
                sym = gs.get(vname)
                if sym:
                    if cpp_type is not None and sym.cpp_type is None:
                        sym.cpp_type = cpp_type
                    # else: cpp_type is None but sym has a type already
                    # (from SymbolCollectorPass) — keep existing type
                    if not sym.cpp_name:
                        sym.cpp_name = safe_ident(vname)

    def _merge_implicit_types(self, gs: ScopedSymbolTable,
                              implicit_types: dict) -> None:
        """Merge ImplicitResolverPass outputs into each scope's HirSymbol."""
        # ── Merge implicit_types into HirSymbol ──
        for (file_id, uname), decls in implicit_types.items():
            gs.set_current_unit(uname)
            for vname, cpp_type in decls.items():
                sym = gs.get(vname)
                if sym:
                    if sym.cpp_type is None:
                        sym.cpp_type = cpp_type
                    if not sym.cpp_name:
                        sym.cpp_name = safe_ident(vname)
        gs.set_current_unit(None)

    def _set_cpp_names(self, gs: ScopedSymbolTable) -> None:
        """Assign cpp_name to every symbol (intrinsic collisions get _)."""
        # ── Set cpp_name for all symbols (including intrinsic name collisions) ──
        # Iterate each scope separately: a name shadowed by a later program
        # unit's scope is invisible to the merged ``gs.items()`` view, so its
        # cpp_name would never be escaped (e.g. a dummy param ``int`` shadowed
        # by another unit's local ``int`` keeps the raw C++ keyword).  The
        # array-wrapping section below relies on the same per-scope iteration.
        from src.intrinsics import FORTRAN_INTRINSIC_TO_C, INTRINSIC_NAMES
        for _unit, vname, sym in gs.items_each_scope():
            sym.cpp_name = safe_ident(sym.cpp_name or vname)
            # Ensure _ suffix when Fortran variable name collides with an intrinsic
            if vname.upper() in FORTRAN_INTRINSIC_TO_C or vname.upper() in INTRINSIC_NAMES:
                if not sym.cpp_name.endswith('_'):
                    sym.cpp_name = sym.cpp_name + '_'

    def _fix_array_extent_names(self, gs: ScopedSymbolTable) -> None:
        """Replace raw Fortran names in CppArrayType extents with cpp_name."""
        # ── Fix up CppArrayType extents that contain raw Fortran names ──
        # Passes before DeclResolutionPass (e.g. TypeDeclPass) may have wrapped
        # types in CppArrayType using raw dimension expression strings.  After
        # cpp_name resolution above, replace any extent that matches a renamed
        # variable with its cpp_name (e.g. "dim" → "dim_" for intrinsic collision).
        #
        # Iterate each scope separately (same pattern as ``_set_cpp_names`` /
        # ``_wrap_array_types``): the extent name is a unit-scoped symbol
        # (PARAMETER / local / dummy), so it must resolve against the array
        # symbol's own program unit.  d548ee7b made ``global_symbols`` a
        # ScopedSymbolTable — the pre-refactor flat ``gs.get`` here silently
        # stopped resolving unit-local extents (no current unit was ever set),
        # regressing ``strings_size_dim`` to an undeclared ``dim`` identifier.
        #
        # Rewrite IN PLACE on the shared CppArrayType object: SymbolCollectorPass
        # assigns the gs symbol's cpp_type the very same object as the
        # HirDeclaration's HirSymbol.cpp_type, so a copy-and-replace would orphan
        # the HirDeclaration side (lowering reads that side) and keep emitting
        # the raw extent name.  ``_resolve_dim_expr`` performs the scoped lookup.
        for _unit, _vname, _sym in gs.items_each_scope():
            gs.set_current_unit(_unit or None)
            _ct = getattr(_sym, 'cpp_type', None)
            if isinstance(_ct, CppArrayType) and _ct.extents:
                for i, _ext in enumerate(_ct.extents):
                    _resolved = _resolve_dim_expr(_ext, gs)
                    if _resolved != _ext:
                        _ct.extents[i] = _resolved
        gs.set_current_unit(None)

    def _wrap_array_types(self, gs: ScopedSymbolTable,
                          ctx: PassContext) -> None:
        """Wrap is_array+dimensions symbols whose cpp_type is not CppArrayType."""
        # ── Array type wrapping (if is_array + dimensions but cpp_type is not CppArrayType) ──
        # Iterate each scope separately: a name declared as an array in several
        # program units has a distinct HirSymbol per scope, and the merged
        # ``gs.items()`` view only exposes the last scope's symbol (e.g. an
        # assumed-size CHARACTER array dummy param shadowed by a same-named
        # fixed array in another unit would never get wrapped).
        for _unit, vname, sym in gs.items_each_scope():
            gs.set_current_unit(_unit or None)
            if sym.is_array and sym.dimensions and sym.cpp_type is not None:
                if not isinstance(sym.cpp_type, CppArrayType):
                    extents, lower_bounds, is_assumed, is_assumed_shape_flag = \
                        array_layout(sym.dimensions, gs)
                    sym.cpp_type = CppArrayType(element_type=sym.cpp_type, extents=extents,
                                                lower_bounds=lower_bounds,
                                                is_assumed_size=is_assumed,
                                                is_assumed_shape=is_assumed_shape_flag)
                elif isinstance(sym.cpp_type, CppArrayType):
                    is_assumed_shape = any(d.dim_expr == ":" for d in sym.dimensions)
                    is_assumed_size = any(d.dim_expr == "*" for d in sym.dimensions)
                    lbs = []
                    for d in sym.dimensions:
                        lb = d.lower if d.lower is not None else 1
                        lbs.append(str(lb))
                    # Parsed expression bounds (upper_expr/lower_expr) are not
                    # representable in an earlier CppArrayType — recompute the
                    # authoritative extents from the HIR expressions
                    # (_array_layout).  Rewrite IN PLACE on the shared
                    # CppArrayType object: SymbolCollectorPass assigns the gs
                    # symbol's cpp_type the very same object as the
                    # HirDeclaration's HirSymbol.cpp_type, and the declaration
                    # lowerer reads that side — a copy would orphan the
                    # HirDeclaration and keep the placeholder "0" extents.
                    has_expr_bounds = any(
                        (d.upper is None and d.upper_expr is not None) or
                        (d.lower is None and d.lower_expr is not None)
                        for d in sym.dimensions)
                    # Create a new CppArrayType if any attribute changed, to avoid
                    # mutating types shared by reference with HirDeclaration's
                    # HirSymbol (set in SymbolCollectorPass).
                    if has_expr_bounds:
                        extents, lower_bounds, is_assumed, is_assumed_shape_flag = \
                            array_layout(sym.dimensions, gs)
                        sym.cpp_type.extents = extents
                        sym.cpp_type.lower_bounds = lower_bounds
                        sym.cpp_type.is_assumed_size = is_assumed
                        sym.cpp_type.is_assumed_shape = is_assumed_shape_flag
                    elif is_assumed_shape != sym.cpp_type.is_assumed_shape \
                            or is_assumed_size != sym.cpp_type.is_assumed_size \
                            or (lbs and lbs != sym.cpp_type.lower_bounds):
                        sym.cpp_type = CppArrayType(
                            element_type=sym.cpp_type.element_type,
                            extents=list(sym.cpp_type.extents),
                            lower_bounds=lbs,
                            is_assumed_shape=is_assumed_shape,
                            is_assumed_size=is_assumed_size,
                        )
                    elif lbs:
                        sym.cpp_type.lower_bounds = lbs

    def _wrap_untyped_arrays(self, gs: ScopedSymbolTable,
                             ctx: PassContext) -> None:
        """Wrap arrays with cpp_type None but a Fortran type set."""
        from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
        from src.ast_nodes import FortranType
        # ── Also handle arrays where cpp_type is None but fortran_type is set ──
        # (e.g. subroutine params declared as "complex :: x(*)" which leave cpp_type=None)
        for _unit, vname, sym in gs.items_each_scope():
            gs.set_current_unit(_unit or None)
            if (sym.is_array and sym.dimensions and sym.cpp_type is None
                    and sym.fortran_type):
                flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                                         compiler=ctx.fortran_compiler)
                # kind 0 = "default kind" (FortranType.kind's own documented
                # sentinel).  This path only has the Fortran type STRING and
                # so has no kind to carry — the string form never encodes one
                # (``sym.kind`` holds it separately) — and passing the string
                # "" here made ``ScalarType.kind`` a str, which serializes and
                # compares as one but is declared ``int`` everywhere.
                ft = FortranType.from_decl(sym.fortran_type, 0, 0)
                elem_type = fortran_to_cpp_type(ft, flags)
                if not is_void_cpp_type(elem_type):
                    extents, lower_bounds, is_assumed, is_assumed_shape_flag = \
                        array_layout(sym.dimensions, gs)
                    sym.cpp_type = CppArrayType(
                        element_type=elem_type, extents=extents,
                        lower_bounds=lower_bounds, is_assumed_size=is_assumed,
                        is_assumed_shape=is_assumed_shape_flag)
        gs.set_current_unit(None)

    def _wrap_cray_pointee_types(self, gs: ScopedSymbolTable,
                                 ctx: PassContext) -> None:
        """Wrap array Cray pointees in CppArrayType (scalars untouched)."""
        # ── Cray pointee view type ──
        # Only wrap pointees with actual array dimensions as CppArrayType.
        # Scalar pointees (pointer(p,a) without dimensions) keep their original type.
        for vname, sym in gs.items():
            if sym.is_cray_pointee and sym.cray_pointer_name:
                # Check if pointee has real array dimensions (not placeholder "0")
                has_real_dims = False
                if sym.dimensions:
                    for d in sym.dimensions:
                        if d.upper is not None and d.upper > 0:
                            has_real_dims = True
                            break
                if not has_real_dims:
                    # Scalar pointee — keep original scalar type
                    # (The CrayPointerFixupPass will handle the dereference)
                    continue
                # Array pointee — wrap in CppArrayType with ALL dimensions
                elem = sym.cpp_type
                if isinstance(elem, CppArrayType):
                    elem = elem.element_type
                if elem is None:
                    elem = CppFundamentalType(F2C_INTEGER_CTOR, ctx.int_width)
                extents = []
                if sym.dimensions:
                    for d in sym.dimensions:
                        lo = d.lower if d.lower is not None else 1
                        if d.upper is not None and d.upper > 0:
                            extents.append(str(d.upper - lo + 1))
                        elif d.upper_expr is not None:
                            upper_str = dim_bound_to_str(
                                d.upper_expr,
                                lambda n: _resolve_dim_expr(n, gs),
                                lambda n: is_param_array(gs, n)) or "0"
                            if lo != 1:
                                extents.append(f"({upper_str})-({lo})+1")
                            else:
                                extents.append(upper_str)
                        elif d.dim_expr:
                            if d.dim_expr == "*":
                                extents.append("0")
                            elif lo != 1:
                                dim_name = _resolve_dim_expr(d.dim_expr, gs)
                                extents.append(f"({dim_name})-({lo})+1")
                            else:
                                extents.append(_resolve_dim_expr(d.dim_expr, gs))
                        else:
                            extents.append("0")
                else:
                    extents.append("0")
                sym.cpp_type = CppArrayType(element_type=elem, extents=extents)

    def _apply_inline_storage_policy(self, gs: ScopedSymbolTable) -> None:
        """Mark provably-local fixed-size arrays for inline storage.

        Runs after every wrap pass, so each symbol's ``CppArrayType`` holds
        its authoritative extents and lower bounds.  The flag is a property of
        the type object (a CppType carries no symbol), and the consumers that
        matter — the declaration lowerer, the emitter, the reference lowerer —
        all reach the type through this same object, so the marker and the
        shape cannot drift apart.

        Written IN PLACE on the shared object, and set (never cleared): this
        pass runs once over a freshly built table, and a symbol that reached
        here as a body-local fixed-size array cannot become a dummy or gain
        SAVE later in the same run.
        """
        for _unit, _vname, _sym in gs.items_each_scope():
            _ct = _sym.cpp_type
            if _may_use_inline_storage(_sym) and isinstance(_ct, CppArrayType):
                _ct.use_inline_storage = True

    def _wrap_f90_pointer_types(self, gs: ScopedSymbolTable) -> None:
        """Rewrite F90 POINTER symbols as scalar_ptr/ptr_array templates."""
        # ── F90 POINTER type wrapping ──
        # Scalar POINTER: real, pointer :: p → f2c::scalar_ptr<f2c_real>
        # Array  POINTER: real, pointer :: p(:) → f2c::ptr_array<f2c_real>
        # Must run AFTER array wrapping above, and must clear is_array/dimensions
        # so that lowering does not re-wrap ptr_array in CppArrayType.
        for vname, sym in gs.items():
            if sym.is_f90_pointer and sym.cpp_type is not None and not sym.is_cray_pointee:
                from src.abi.types import type_to_string
                elem_str = type_to_string(sym.cpp_type)
                if sym.is_array:
                    # Array pointer — use ptr_array<T>
                    # Strip any array wrapper if present (keep element type)
                    if isinstance(sym.cpp_type, CppArrayType):
                        elem_str = type_to_string(sym.cpp_type.element_type)
                    sym.cpp_type = CppTemplateType(
                        kind=KIND_PTR_ARRAY, name=ptr_array_type_name(elem_str))
                    # ptr_array is self-contained — prevent re-wrapping by lowering
                    sym.is_array = False
                    sym.dimensions = []
                else:
                    # Scalar pointer — use scalar_ptr<T>
                    sym.cpp_type = CppTemplateType(
                        kind=KIND_SCALAR_PTR, name=scalar_ptr_type_name(elem_str))

    def _sync_module_var_types(self, gs: ScopedSymbolTable,
                               ctx: PassContext) -> None:
        """Refresh ModuleUsePass type snapshots after array-layout resolution.

        ModuleUsePass (Phase 1) snapshots each module variable's type into
        ``ctx.module_vars`` BEFORE DeclResolutionPass resolves the
        authoritative array layout (extents / lower bounds) from the HIR
        dimension expressions.  A module variable whose explicit-shape extent
        is a cross-module kind-parameterized PARAMETER expression
        (``CCELDT(0:MELDTS-1)`` with MELDTS an INTEGER(LONG) PARAMETER of
        another module) is snapshotted with the ast_to_hir placeholder extent
        "(0)-(0)+1"; the symbol table is corrected here, so the snapshot
        lowering reads to emit module globals must be refreshed to the
        resolved type — same pattern as KindResolutionPass /
        CharLenResolutionPass refreshing the element type
        (module_type_snapshots.sync_module_type_snapshots).
        """
        mv = ctx.module_vars or {}
        if not mv:
            return
        for mname, entries in mv.items():
            gs.set_current_unit(mname)
            for entry in entries:
                vname = entry.get("name")
                if not vname:
                    continue
                sym = gs.get(vname)
                if sym is not None and sym.cpp_type is not None:
                    entry["cpp_type"] = sym.cpp_type
            gs.set_current_unit(None)

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        gs = ctx.global_symbols
        if not gs:
            return PassResult.success(input_data)

        type_decls = ctx.type_decls or {}
        implicit_types = ctx.implicit_types or {}

        # ── Merge type_decls / implicit_types into HirSymbol ──
        self._merge_type_decls(gs, type_decls)
        self._merge_implicit_types(gs, implicit_types)

        # ── cpp_name + array type normalization ──
        self._set_cpp_names(gs)
        self._fix_array_extent_names(gs)
        self._wrap_array_types(gs, ctx)
        self._wrap_untyped_arrays(gs, ctx)
        self._wrap_cray_pointee_types(gs, ctx)
        self._wrap_f90_pointer_types(gs)
        self._apply_inline_storage_policy(gs)
        # ModuleUsePass snapshotted module-variable types before this pass
        # resolved the authoritative array layout — refresh the snapshots so
        # lowering (which reads ``module_vars`` to emit module globals) sees
        # the same extents as the symbol table.
        self._sync_module_var_types(gs, ctx)

        return PassResult.success(input_data)
