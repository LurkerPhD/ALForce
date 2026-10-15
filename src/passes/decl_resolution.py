"""
Declaration resolution pass.

Combines outputs of SymbolCollectorPass, TypeDeclPass, and ImplicitResolverPass
to write fully-resolved cpp_type, cpp_name, and init_value_str onto every
HirSymbol in ctx.global_symbols.

After this pass, _lower_hir_decl becomes a trivial CppVarDecl emitter.
"""

from __future__ import annotations
from typing import Any, Iterator, Optional, Set, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.symbol_table import ScopedSymbolTable
from src.cpp_ir.cpp_types import (
    is_void_cpp_type,
    CppFundamentalType, CppArrayType, CppStringType,
    CppTemplateType, CppNamedType, KIND_PTR_ARRAY, KIND_SCALAR_PTR,
    char_kind_of,
)
from src.abi.mangle import safe_ident
from src.abi.names import F2C_INTEGER_CTOR
from src.hir.dim_expr import (
    dim_bound_to_str, array_layout, is_param_array,
)
from src.type_mapping import (
    ptr_array_type_name, scalar_ptr_type_name, fortran_char_type_name,
)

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
                          "module_vars", "external_module_use"}
    produces: Set[str] = {"global_symbols", "module_vars",
                          "external_module_use"}

    def _merge_type_decls(self, gs: ScopedSymbolTable, type_decls: dict) -> None:
        """Merge TypeDeclPass outputs into each scope's HirSymbol."""
        # ── Merge type_decls into HirSymbol ──
        for (file_id, uname), decls in type_decls.items():
            gs.set_current_unit(uname, file_id=file_id or "")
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
            gs.set_current_unit(uname, file_id=file_id or "")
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
        # MODULE-scope variables are already declared as the descriptor when
        # their defining module emits them (the emitter's ``gv.module_name``
        # branch), and inside that module every reference reaches them through
        # the mangled ``F2C_ABI_MODULE(mod, name)`` symbol.  The owning-
        # descriptor flag below is the BODY-LOCAL rule and must not touch
        # them: it would put a bare ``name`` reference (correct for a local)
        # where the mangled symbol belongs.  ``ctx.module_vars`` is the
        # dedicated structure that answers this, keyed by module name — the
        # unit key ``items_each_scope`` yields for a module scope.
        _module_var_names = {
            _m: {_e.get("name") for _e in _entries}
            for _m, _entries in (getattr(ctx, 'module_vars', None) or {}).items()}
        # ── Array type wrapping (if is_array + dimensions but cpp_type is not CppArrayType) ──
        # Iterate each scope separately: a name declared as an array in several
        # program units has a distinct HirSymbol per scope, and the merged
        # ``gs.items()`` view only exposes the last scope's symbol (e.g. an
        # assumed-size CHARACTER array dummy param shadowed by a same-named
        # fixed array in another unit would never get wrapped).
        for _unit, vname, sym in gs.items_each_scope():
            gs.set_current_unit(_unit or None)
            _is_module_var = vname in _module_var_names.get(_unit or "", set())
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
                # ── Owning-descriptor authority for a LOCAL deferred-shape array ──
                # An ALLOCATABLE/POINTER array has storage a compiler-layout
                # descriptor owns: the object the program re-sizes with
                # ALLOCATE/DEALLOCATE and hands on whole.  Its C++ form is that
                # descriptor (``f2c::array<T,N,f2c::abi>``) and NOT the owning
                # ``f2c::arr`` container, for one reason that no lowering can
                # patch around: an array passed as an ACTUAL to an allocatable
                # dummy must be the SAME object the callee ALLOCATEs into, and
                # ``&arr`` is not a Fortran descriptor at all.  A module-scope
                # deferred-shape array already declares as this descriptor (its
                # LINKER SYMBOL must be one); a local one declares as an
                # ``f2c::arr``, so the two representations of one Fortran
                # concept drifted and the call ABI could not be uniform.
                #
                # Set HERE, where the declaration's type is decided once for
                # every consumer (the module wrap above and the scalar
                # ALLOCATABLE wrap below are the same pattern), and recorded on
                # the shared ``CppArrayType`` object in place so the
                # HirDeclaration's own symbol sees it too.  Never on a DUMMY:
                # its ABI slot IS the descriptor already.  Never without a
                # deferred dimension: an ALLOCATABLE/POINTER declared with an
                # explicit shape is a fixed-size object whose ``f2c::arr`` view
                # is correct and cheaper.  Never on a MODULE-level array: it is
                # already a descriptor through the module path, and its body
                # reaches it by the mangled symbol.
                #
                # The ELEMENT type is NOT a discriminator.  An ALLOCATABLE
                # array of a DERIVED type needs the same descriptor as an
                # intrinsic one: F2018 15.5.2.4 makes the dummy the ACTUAL
                # whatever the element is, so the callee's ALLOCATE /
                # DEALLOCATE / MOVE_ALLOC must land on the caller's array.
                # Excluding it emitted the local as the ``f2c::arr`` container,
                # which is not a descriptor at all, so the call site could only
                # rebuild a THROWAWAY one over the buffer
                # (``fortran_array<T,N>::from_contiguous``) — the callee's
                # DEALLOCATE then released the CALLER's storage while its
                # ALLOCATE went to the temporary (caller kept its old size and
                # its old elements), and destroying the temporary double-freed
                # the caller's block.  Measured:
                # ``gap_alloc_derived_elem_dummy_actual``.  The derived-type
                # struct IS the element's Fortran layout — that is what the
                # derived-type ABI is — so this descriptor is as faithful for it
                # as for a fundamental element.
                #
                # A CHARACTER element keeps its own array authority (the
                # ``fstring`` element types and the descriptor's runtime element
                # length), so it stays with the representation that authority
                # selects — EXCEPT the deferred-length one, whose element marker
                # ``fstring<0>`` is by construction the runtime-length element
                # the descriptor carries.
                if (sym.is_array
                        and (sym.is_allocatable or sym.is_f90_pointer)
                        and not sym.is_dummy
                        and not _is_module_var
                        and isinstance(sym.cpp_type, CppArrayType)
                        and (not isinstance(sym.cpp_type.element_type,
                                            CppStringType)
                             or sym.cpp_type.element_type.deferred)
                        and any(d.dim_expr == ":" for d in sym.dimensions)):
                    sym.cpp_type.owning_descriptor = True

    def _recompute_expr_extents(self, ctx: PassContext) -> None:
        """Recompute expression-bound array extents on each declaration's OWN symbol.

        An expression bound (``X( 5*NMAX )``) is not representable at the
        type-mapping layer, so ``ast_to_hir`` writes a placeholder ``"0"``
        extent and the authoritative value is recomputed here from the HIR
        expression (see ``DeclResolutionPass._wrap_array_types``).

        That recompute walks ``gs.items_each_scope()``, which cannot reach
        every symbol: ``ScopedSymbolTable.enter_scope`` keys the per-unit
        scope dict by unit NAME alone (it must — same-named CONTAINS
        subprograms in one host share a scope), so when two FILES declare the
        same unit name the second registration REUSES the first's dict and
        its symbols overwrite the first file's under the same key.  The first
        file's ``HirSymbol`` is then orphaned — absent from the dict, so
        ``items_each_scope`` never yields it and the placeholder survives.
        Lowering reads that orphan (``stmt_hir._decl_emit_var``), so the array
        is emitted with extent 0 and any write to it is a heap overflow.

        Corpus: ``schkee.F`` + ``xeigtsts_64_sources/schkee_64.F`` are both
        ``PROGRAM SCHKEE`` (likewise ``sblat2.f`` + ``sblat2_64.f``), so the
        32-bit twin kept ``x(0)`` while the ``_64`` twin got ``5 * nmax`` —
        and ``sckglm``/``smvch`` segfaulted on the zero-extent one.

        Walking the HIR tree reaches every declaration by construction, so no
        symbol can be missed because a name-keyed table lost it.
        """
        for hu, sym in self._iter_decl_symbols(ctx):
            dims = getattr(sym, 'dimensions', None)
            if not (getattr(sym, 'is_array', False) and dims):
                continue
            if not any((d.upper is None and d.upper_expr is not None)
                       or (d.lower is None and d.lower_expr is not None)
                       for d in dims):
                continue
            gs = ctx.global_symbols
            gs.set_current_unit(hu.name.lower() or None,
                                file_id=hu.file_id or "")
            extents, lower_bounds, is_assumed, is_assumed_shape_flag = \
                array_layout(dims, gs)
            ct = getattr(sym, 'cpp_type', None)
            if isinstance(ct, CppArrayType):
                ct.extents = extents
                ct.lower_bounds = lower_bounds
                ct.is_assumed_size = is_assumed
                ct.is_assumed_shape = is_assumed_shape_flag
            elif ct is not None:
                sym.cpp_type = CppArrayType(
                    element_type=ct, extents=extents,
                    lower_bounds=lower_bounds,
                    is_assumed_size=is_assumed,
                    is_assumed_shape=is_assumed_shape_flag)
        ctx.global_symbols.set_current_unit(None)

    @staticmethod
    def _iter_decl_symbols(ctx: PassContext) -> Iterator[Tuple[Any, Any]]:
        """Yield ``(unit, HirSymbol)`` for every declaration symbol in the HIR.

        Recurses through ``HirUnit.contains`` (a nested internal subprogram is
        a unit in its own right) and skips meta declarations — PARAMETER /
        COMMON / EXTERNAL carry no array shape of their own.
        """
        from src.hir.nodes import HirDeclaration
        stack = list(getattr(ctx, 'hir_units', None) or [])
        while stack:
            hu = stack.pop()
            stack.extend(getattr(hu, 'contains', None) or [])
            for stmt in (getattr(hu, 'body', None) or []):
                if isinstance(stmt, HirDeclaration) and not stmt.is_meta:
                    for sym in stmt.variables:
                        yield hu, sym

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

    def _wrap_f90_pointer_types(self, gs: ScopedSymbolTable,
                                ctx: PassContext) -> None:
        """Rewrite F90 POINTER symbols as scalar_ptr/ptr_array templates."""
        # ── F90 POINTER type wrapping ──
        # Scalar POINTER: real, pointer :: p → f2c::scalar_ptr<f2c_real>
        # Array  POINTER: real, pointer :: p(:) → f2c::ptr_array<f2c_real>
        # Must run AFTER array wrapping above, and must clear is_array/dimensions
        # so that lowering does not re-wrap ptr_array in CppArrayType.
        #
        # Iterate EVERY scope, not the merged ``gs.items()`` view: the merged
        # view keeps only ONE HirSymbol per name (the last scope to declare it),
        # so when the same name is a POINTER dummy in one unit and a plain
        # object in another, only one of those scopes' symbols was rewritten —
        # the pointer one kept its bare value type, and its unit's lowering then
        # emitted ``T& p = *static_cast<T*>(_p_p);`` against an ABI descriptor.
        # Same per-scope convention (and same reason) as
        # ``_wrap_scalar_allocatable_types`` below.  A symbol object reachable
        # from two scopes is wrapped once — it is one object.
        #
        # A MODULE-level ARRAY is the one exception, and for the reason stated
        # in ``_wrap_array_types`` above: it is already declared as its
        # descriptor by the module path (``ctx.module_vars`` / the emitter's
        # ``module_name`` branch), and every consumer reads that snapshot.  A
        # POINTER array at module scope (``real, pointer :: a(:)`` as a module
        # variable) is therefore left as the module's own ``f2c::arr`` view —
        # rewriting it to ``ptr_array`` here would disagree with the type its
        # declaration and every using unit already carry.  The scalar case has
        # no such descriptor, so a module SCALAR pointer still needs wrapping
        # (``integer, pointer :: p`` → ``scalar_ptr``), and does get it.
        _module_var_names = {
            _m: {_e.get("name") for _e in _entries}
            for _m, _entries in (getattr(ctx, 'module_vars', None) or {}).items()}
        seen: Set[int] = set()
        for _unit, vname, sym in gs.items_each_scope():
            if id(sym) in seen:
                continue
            seen.add(id(sym))
            if sym.is_f90_pointer and sym.cpp_type is not None and not sym.is_cray_pointee:
                from src.abi.types import type_to_string
                elem_str = type_to_string(sym.cpp_type)
                if sym.is_array:
                    if vname in _module_var_names.get(_unit or "", set()):
                        continue
                    # Array pointer — use ptr_array<T>
                    # Strip any array wrapper if present (keep element type)
                    elem = sym.cpp_type
                    if isinstance(sym.cpp_type, CppArrayType):
                        elem = sym.cpp_type.element_type
                        elem_str = type_to_string(elem)
                    sym.cpp_type = CppTemplateType(
                        kind=KIND_PTR_ARRAY, name=ptr_array_type_name(elem_str),
                        element_type=elem)
                    # ptr_array is self-contained — prevent re-wrapping by lowering
                    sym.is_array = False
                    sym.dimensions = []
                else:
                    # Scalar pointer — use scalar_ptr<T>
                    sym.cpp_type = CppTemplateType(
                        kind=KIND_SCALAR_PTR, name=scalar_ptr_type_name(elem_str),
                        element_type=sym.cpp_type)

    def _wrap_scalar_allocatable_types(self, gs: ScopedSymbolTable) -> None:
        """Give a SCALAR ALLOCATABLE its owning descriptor type.

        A scalar ALLOCATABLE (``type(error_type), allocatable :: error``,
        ``integer, allocatable :: idata``, ``character(:), allocatable ::
        message``) is not a value: it is a descriptor that may or may not
        hold an element, and the three operations Fortran performs on it —
        ``ALLOCATE``/``DEALLOCATE``/``ALLOCATED`` — are the descriptor's own
        state.  The array case has always had an owning type selected for it
        (``f2c::arr`` by the array wrap above); the SCALAR case kept the bare
        value type, so the attribute was dropped at the TYPE layer and every
        site downstream inherited the loss: the declaration emitted
        ``error_type error;``, and ``ALLOCATE``/``DEALLOCATE``/``ALLOCATED``
        emitted ``.resize()``/``.deallocate()``/``f2c::allocated(...)``
        against a type that has none of them.  Selecting the descriptor HERE,
        where the declaration's type is decided once for every consumer, is
        what keeps the declaration and its uses from describing different
        objects.

        Two owning descriptors, one per family, and the choice is the same
        one a CHARACTER already makes elsewhere in this pipeline:

        * a deferred-length CHARACTER ALLOCATABLE (``character(:),
          allocatable``) is the compiler-layout scalar descriptor
          (``f2c::fortran_char``) — the object a native Fortran module
          defines for that declaration, which is what makes the mixed
          build's two sides agree on the symbol's layout;
        * every other scalar ALLOCATABLE is ``f2c::scalar_ptr<T>`` — the
          owning descriptor of the element type.

        Scalar only.  An array ALLOCATABLE is already owned by its array
        wrap (``f2c::arr`` / the descriptor mirror), so wrapping it again
        would put an array container behind a scalar descriptor.
        """
        from src.abi.types import type_to_string
        # Iterate EVERY scope, not the merged ``gs.items()`` view: a dummy
        # declared in several units under one name (RAISE / IS_RAISED / CLEAR
        # all naming their dummy ``error``) collapses to a single symbol in
        # the merged view, so only one of them was rewritten and the others
        # kept the bare value type — the declaration and the body then
        # described different objects in the very units that asked for a
        # descriptor.  Same per-scope convention as ``_set_cpp_names``.
        for _unit, vname, sym in gs.items_each_scope():
            if (not sym.is_allocatable or sym.is_array
                    or sym.is_cray_pointee or sym.is_f90_pointer):
                # ``is_f90_pointer`` objects were already wrapped by
                # ``_wrap_f90_pointer_types`` above — wrapping again here
                # would nest a descriptor inside a descriptor.
                continue
            if sym.cpp_type is None:
                continue
            if isinstance(sym.cpp_type, CppStringType):
                # Deferred-length CHARACTER: the deferred marker IS the
                # allocatable-ness (CHARACTER(LEN=:) is legal only with
                # ALLOCATABLE or POINTER), so mark the type rather than
                # keeping a second list of names here — type_to_string then
                # renders the descriptor, and CharLenResolutionPass can ask
                # the type which objects own their storage.
                if sym.cpp_type.deferred and not sym.cpp_type.allocatable:
                    sym.cpp_type = CppStringType(
                        length=sym.cpp_type.length, deferred=True,
                        allocatable=True,
                        char_kind=char_kind_of(sym.cpp_type))
                continue
            sym.cpp_type = CppTemplateType(
                kind=KIND_SCALAR_PTR,
                name=scalar_ptr_type_name(type_to_string(sym.cpp_type)),
                element_type=sym.cpp_type)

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

    def _fold_module_array_extents(self, gs: ScopedSymbolTable,
                                   ctx: PassContext) -> None:
        """Make a module array's DIMENSION bounds a compile-time shape.

        A module array's bound may name a PARAMETER the module imported
        (``CHARACTER(8) :: ELMTYP(METYPE)``, ``WRT_BUG(0:MBUG-1)``).  Two
        things must happen to such a bound, and neither is optional:

        1. **Substitute** the PARAMETER's value (``MBUG`` -> ``10``), so the
           USING unit computes the extent the DEFINING unit does.
        2. **Fold** the resulting constant expression (``(10 - 1)-(0)+1`` ->
           ``10``), so the shape is a VALUE and not merely a constant-
           expression string.  ``_array_shape_is_compile_time`` -- the single
           shape fact behind both ``module_array_is_farrs`` and
           ``local_array_is_farrs`` -- accepts an extent only when it is a
           plain integer, because that string becomes the ``farrs`` template
           argument.  Substitution alone leaves ``(10 - 1)-(0)+1``, which the
           predicate rejects: measured on the corpus, the array stayed a BARE
           C ARRAY (no ``operator()``) with 149 flat ``wrt_bug[`` accesses.

        There are TWO snapshots of every such declaration and they must agree:

        * ``ctx.module_vars`` -- the module's own, refreshed from the symbol
          table by ``_sync_module_var_types`` immediately above (which leaves
          the substituted-but-unfolded ``"(10 - 1)-(0)+1"``);
        * ``ctx.external_module_use`` -- the SAME declaration, copied by
          ModuleUsePass at USE-registration time and refreshed by nothing, so
          it still carries that pass's Phase 1 placeholder ``"(0)-(0)+1"``.
          Folding only the first fixes the defining header and leaves every
          using header emitting ``extern f2c_i4 ...[ ]`` for the same symbol
          (measured) -- the two sides then disagree about one declaration,
          which is the conflicting-declaration failure this whole lane exists
          to remove.

        The second snapshot is therefore re-read from the symbol table first
        (the module that OWNS the name, per ``info["module"]``), then folded
        exactly like the first.  A name the symbol table does not hold (a
        native-Fortran module that was never converted) keeps its type
        untouched.

        A bound that does not resolve is left as it was; both sides then keep
        the same symbolic string and agree on the flat form.
        """
        import re as _re
        from src.cpp_ir.cpp_types import CppArrayType
        from src.hir.dim_expr import fold_const_extent as _fold

        def _substitute(text: str, scope: str) -> Tuple[str, bool]:
            """Replace every PARAMETER of *scope* named in *text* by its value.

            A PARAMETER symbol carries its value as a ``HirLiteral`` in
            ``init_value`` -- NOT in ``init_value_str``, which is empty for a
            symbol that arrived through USE (measured: ``ivs=''`` while
            ``init_value`` held ``HirLiteral(value=10)``).  Reading the string
            form silently skipped every imported constant.

            Only an INTEGER literal is substituted: a value that is not a
            plain integer must not be folded into a bound, or the two sides
            would compute different numbers for one declaration.
            """
            from src.hir.nodes import HirLiteral as _HL
            gs.set_current_unit(scope)
            out, hit = text, False
            for name in set(_re.findall(r'[A-Za-z_]\w*', text)):
                rs = gs.get(name) or gs.get(name.lower())
                if rs is None or not getattr(rs, 'is_parameter', False):
                    continue
                iv = getattr(rs, 'init_value', None)
                if not isinstance(iv, _HL):
                    continue
                val = str(getattr(iv, 'value', '')).strip()
                if not val.isdigit():
                    continue
                out = _re.sub(r'\b' + _re.escape(name) + r'\b', val, out)
                hit = True
            return out, hit

        def _folded(ct: Any, scope: str) -> Optional[CppArrayType]:
            """Substitute + fold *ct*'s extents; None when nothing changed."""
            if not isinstance(ct, CppArrayType) or not ct.extents:
                return None
            changed = False
            new_ext = []
            for e in ct.extents:
                t = str(e).strip()
                # ``"0"`` is the UNKNOWN-extent marker and ``"(0)-(0)+1"``
                # its expression form -- NOT sizes.  ``fold_const_extent``
                # would turn the latter into the literal ``1``, declaring a
                # 10-element array with a 1-element buffer: a silent overrun.
                # The marker is preserved verbatim, which also keeps the array
                # a bare C array on both sides, as it must be.
                if t in ("0", "(0)-(0)+1"):
                    new_ext.append(e)
                    continue
                out, hit = _substitute(t, scope)
                # ``fold_const_extent`` leaves anything it cannot prove (a live
                # symbol, ``/``, ``**``) verbatim, so an unresolved bound is
                # unchanged -- exactly the case that must stay flat.
                folded = _fold(out)
                new_ext.append(folded)
                changed = changed or hit or folded != t
            if not changed:
                return None
            return CppArrayType(
                element_type=ct.element_type, extents=new_ext,
                lower_bounds=list(ct.lower_bounds or []),
                is_c_array=ct.is_c_array,
                is_assumed_size=ct.is_assumed_size,
                is_assumed_shape=ct.is_assumed_shape,
                view_base=ct.view_base)

        for mname, entries in (ctx.module_vars or {}).items():
            for entry in entries:
                new = _folded(entry.get("cpp_type"), mname)
                if new is not None:
                    entry["cpp_type"] = new
        for imports in (ctx.external_module_use or {}).values():
            for local, info in (imports or {}).items():
                if not info:
                    continue
                owner = info.get("module") or ""
                orig = info.get("name") or local
                if owner:
                    # The declaration the OWNER resolved (symbol table), which
                    # is the same one ``module_vars`` carries above.
                    gs.set_current_unit(owner)
                    sym = gs.get(orig) or gs.get(orig.lower())
                    if sym is not None and sym.cpp_type is not None:
                        info["cpp_type"] = sym.cpp_type
                new = _folded(info.get("cpp_type"), owner)
                if new is not None:
                    info["cpp_type"] = new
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
        self._recompute_expr_extents(ctx)
        self._wrap_untyped_arrays(gs, ctx)
        self._wrap_cray_pointee_types(gs, ctx)
        self._wrap_f90_pointer_types(gs, ctx)
        self._wrap_scalar_allocatable_types(gs)
        # ModuleUsePass snapshotted module-variable types before this pass
        # resolved the authoritative array layout — refresh the snapshots so
        # lowering (which reads ``module_vars`` to emit module globals) sees
        # the same extents as the symbol table.
        self._sync_module_var_types(gs, ctx)
        self._fold_module_array_extents(gs, ctx)
        self._mark_local_inline_arrays(gs, ctx)
        self._mark_param_array_globals(gs)

        return PassResult.success(input_data)

    def _mark_param_array_globals(self, gs: ScopedSymbolTable) -> None:
        """Record on the symbol that a PARAMETER array is a bare C array.

        A PARAMETER array constant is emitted as ``static T name[N]`` — the
        initializer list attaches to that raw form and not to ``f2c::arr`` —
        both for a file-local PARAMETER and for a module PARAMETER array a
        USING unit materializes its own copy of.  The emitter states that by
        building a copy of the type with ``is_c_array=True``; the SYMBOL's
        type kept saying ``False``, so a body-side reader could not tell such
        an array from an ``f2c::arr`` and had to re-derive the fact from the
        symbol flags.  Those re-derivations drift: one agreed with emission
        about ``[]`` while ``elem_form_of`` — the authority for the subscript
        FORM — read the type and answered ``operator()``, so ``ID(K)``
        rendered as ``id(k)`` against ``static f2c_i4 id[4]`` ("'id' cannot be
        used as a function") and ``SSV(LL)`` as ``ssv(ll)`` against
        ``static f2c_r8 ssv[5]`` (gap_param_array_subscript,
        gap_module_param_array_value_ref).

        Recording the declaration on the type it belongs to is the fix, not
        another predicate: every reader of the type gets one answer.
        """
        for _unit, _vname, sym in gs.items_each_scope():
            if not sym.is_parameter or not sym.is_array:
                continue
            ct = sym.cpp_type
            if isinstance(ct, CppArrayType) and ct.extents:
                # A PARAMETER array whose SHAPE is a compile-time fact is
                # declared as the same inline type every other
                # statically-shaped array gets, so its elements are written
                # the way Fortran writes them.  The bare C array was a
                # consequence of the heap-backed ``f2c::arr`` the initializer
                # list could not attach to; the declaration is now ``farrs``,
                # whose only member IS the element buffer, so the list
                # attaches to it exactly the same way.  Only a shape that is
                # NOT compile-time keeps the raw form (it has no inline
                # buffer to declare).
                from src.type_mapping import _array_shape_is_compile_time
                if not _array_shape_is_compile_time(ct):
                    ct.is_c_array = True

    def _mark_local_inline_arrays(self, gs: ScopedSymbolTable,
                                  ctx: PassContext) -> None:
        """Clear body-local arrays for the inline-storage declaration.

        A local array with a compile-time shape is declared ``f2c::farrs``
        (inline storage, no allocation) instead of the owning ``f2c::arr``
        (heap storage, malloc/free on every construction)
        when it is never used as a whole array.  See
        ``src/hir/array_use.py`` for why that clearance is required and why
        it can only be computed here: this pass holds both the symbol table
        (the shape) and the HIR (the uses), while ``decl_hir`` — the file
        that lowers the declaration — sees an empty symbol table.

        Conservative by construction: a name absent from the walk's result
        is NOT cleared, so an unrecognized use keeps the ``arr`` declaration
        rather than converting it.
        """
        from src.cpp_ir.cpp_types import CppArrayType, CppFundamentalType
        from src.hir.array_use import names_used_whole

        # The walk needs each name's rank to tell a rank-matching element
        # subscript from a flat one, so publish the ranks it asks for.  Keyed
        # by (unit, name) — a name alone cannot identify a scope.  Every
        # declared name is published (a scalar as rank 0): a scope that
        # declares a SCALAR of the name is what a reference there resolves
        # to, and it must answer before any outer array of the same name.
        rank_map = {}
        for unit, _vname, sym in gs.items_each_scope():
            rank = len(sym.dimensions) if (sym.is_array and sym.dimensions) else 0
            rank_map[((unit or "").lower(), sym.name.lower())] = rank

        def _rank_of(chain: list[str], name_lower: str) -> int:
            # Innermost-first through the reference's scope chain, exactly as
            # Fortran resolves the name: the first scope that DECLARES it
            # answers, even when the answer is a scalar (which shields an
            # outer array of the same name).  The walk hands us the chain
            # because a reference inside a CONTAINS child resolves through
            # its hosts (``src/hir/array_use.py``).
            for scope in chain:
                key = (scope, name_lower)
                if key in rank_map:
                    return rank_map[key]
            return 0

        whole = names_used_whole(getattr(ctx, 'hir_units', None) or [], _rank_of)
        if not whole:
            return
        for unit, _vname, sym in gs.items_each_scope():
            if not sym.is_array or not isinstance(sym.cpp_type, CppArrayType):
                continue
            if (sym.is_dummy or sym.is_common or sym.is_parameter
                    or sym.is_cray_pointee or sym.is_equivalence
                    or sym.init_value is not None
                    or sym.storage_class not in ("", "LOCAL")):
                continue
            # Only a FUNDAMENTAL element type (numeric / logical) converts.
            # ``farrs`` declares ``T _buf[N]{}``, so its storage is
            # value-initialized; two contracts depend on which element types
            # are in scope here:
            #
            # * a CHARACTER element has no zero-fill of its own — the
            #   ``--finit-local-zero`` path reaches it through the runtime's
            #   fill constructor, and a dynamic-length element additionally
            #   needs ``resize_each``, which only ``arr`` has
            #   (gap_char_array_len_dummy_substr_write);
            # * a DERIVED-type element is OUTSIDE the flag's scope entirely
            #   (-finit-derived is a separate switch, measured byte-identical
            #   assembly), so value-initializing it is the divergence
            #   ``test_finit_local_zero_covers_only_fundamental_element_types``
            #   pins.
            #
            # Excluding them is the conservative direction: a missed
            # optimization, never a mistyped declaration.
            if not isinstance(sym.cpp_type.element_type, CppFundamentalType):
                continue
            if sym.name.lower() in whole.get((unit or "").lower(), ()):
                continue
            sym.cpp_type.local_inline_storage = True
