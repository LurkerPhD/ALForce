"""
Parameter type resolution pass.

Resolves HirParam.cpp_type for every HirUnit BEFORE lowering,
so LowerToCppIRPass doesn't need to do multi-level type fallback.

Reads HirDeclarations in unit body + global_symbols + implicit_types.
Writes hp.cpp_type directly onto each HirParam.
"""

from __future__ import annotations
from typing import Any, Dict, List, Optional, Set, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import is_void_cpp_type
from src.cpp_ir.cpp_types import (CppFundamentalType, CppType,
    CppArrayType)
from src.hir.implicit import default_implicit_cpp_type
from src.hir.owning import is_assumed_shape_decl, owning_descriptor_type
from src.hir.nodes import HirDeclaration, HirParam, HirUnit, HirSymbol
from src.symbol_table import ScopedSymbolTable, unit_scope_key
from src.hir.dim_expr import array_layout, has_assumed_rank


class ParamTypeResolutionPass(Pass):
    """Resolve HirParam.cpp_type from HIR declarations.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (side effect: hu.params[i].cpp_type resolved)
    """

    name = "param-type-resolution"
    description = "Resolve HirParam types before lowering"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols", "implicit_types"}
    produces: Set[str] = {"hir_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        h_units = ctx.hir_units or []
        gs = ctx.global_symbols
        impl_types = ctx.implicit_types or {}

        # file_id is now available directly on each HirUnit via hu.file_id,
        # populated during FortranASTToHIRPass.  No need to read input_data.

        for hu in h_units:
            file_id = hu.file_id
            self._resolve_unit_tree(hu, file_id, gs, impl_types, ctx)

        gs.set_current_unit(None)
        return PassResult.success(input_data)

    def _resolve_unit_tree(self, hu: HirUnit, file_id: str,
                           gs: ScopedSymbolTable,
                           impl_types: Dict[tuple, Dict[str, Any]],
                           ctx: PassContext,
                           host_key: Optional[Tuple[str, str]] = None) -> None:
        """Resolve params for *hu* and, recursively, every CONTAINS descendant.

        The recursion mirrors SymbolCollector's descent (and Fortran host
        association): a nested internal subprogram (module → subprogram →
        internal subprogram) resolves its dummies in its own scope just like
        a direct CONTAINS child.  Without it the innermost child's
        ``HirParam.cpp_type`` stays None and its lambda's void* deref block
        is empty — a typed dummy is never rebuilt in the generated lambda
        (gap_internal_subr_module_var_array_arg: the inner child's INTEGER
        dummy J lowered to nothing → 'j' not declared in this scope).
        """
        gs.set_current_unit(hu.name.lower(), host_key=host_key,
                            file_id=hu.file_id or "")
        self._resolve_unit_params(hu, file_id, gs, impl_types, ctx)
        for child in getattr(hu, 'contains', []):
            self._resolve_unit_tree(child, file_id, gs, impl_types, ctx,
                                    host_key=unit_scope_key(hu))

    def _resolve_fortran_type_decl(self, sym: HirSymbol, stmt: HirDeclaration,
                                   gs: ScopedSymbolTable,
                                   ctx: PassContext) -> Optional[CppType]:
        """Resolve a declaration whose symbol carries a Fortran type string.

        Meta declarations carry ``fortran_type=""`` (ast_to_hir — they have
        no Fortran type of their own), so only genuine type strings reach
        here.  Returns the resolved C++ type, or None when unresolved.
        """
        from src.ast_nodes import FortranType
        from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler)
        ft = FortranType.from_decl(sym.fortran_type, stmt.kind, stmt.length)
        resolved = fortran_to_cpp_type(ft, flags)
        if is_void_cpp_type(resolved):
            return None
        # Wrap in CppArrayType if the declaration has array dimensions
        dims = getattr(sym, 'dimensions', [])
        if getattr(sym, 'is_array', False) and dims:
            extents, lower_bounds, is_assumed, \
                is_assumed_shape_flag = array_layout(dims, gs)
            # The DUMMY attribute is a property of the NAME in this unit's
            # scope (``SymbolCollector`` records it there), not of the
            # declaration's own ``HirSymbol`` — the same authority
            # ``_collect_cpp_type_decl`` below reads, and for the same
            # reason: asking the declaration answers "not a dummy" for every
            # dummy, which inverts ``is_assumed_shape_decl``.  An
            # ALLOCATABLE dummy ``(:)`` then lost ``is_assumed_shape`` and
            # crossed the ABI as a static zero-extent array, so the callee's
            # ALLOCATE grew a local copy and the caller's array was left
            # empty (measured: gap_dg_char_expr_3's
            # ``character(len=*), intent(out), allocatable :: yy(:)``,
            # ``SIZE(xx,1)`` still 2 after the callee allocated ``yy(1)``).
            _attr_sym = gs.get((sym.name or '').lower())
            resolved = CppArrayType(
                element_type=resolved,
                extents=extents,
                lower_bounds=lower_bounds,
                is_assumed_size=is_assumed,
                is_assumed_shape=(is_assumed_shape_flag
                                  and is_assumed_shape_decl(
                                      _attr_sym if _attr_sym is not None
                                      else sym)),
                is_assumed_rank=has_assumed_rank(dims))
        return resolved

    def _collect_declared_param_types(self, hu: HirUnit, gs: ScopedSymbolTable,
                                      ctx: PassContext) -> Dict[str, CppType]:
        """Collect explicitly declared variable types from this unit's HirDeclarations.

        Returns ``{var_name: cpp_type}`` for declarations with a resolved C++
        type.  EXTERNAL declarations are skipped (they declare procedure
        pointers, resolved as void* in the param step).
        """
        # ── Collect explicitly declared variable types from HirDeclarations ──
        # Build a map: var_name → (cpp_type, is_array, dimensions)
        from src.hir.nodes import HirDeclaration
        declared_types: Dict[str, CppType] = {}
        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration):
                continue
            # Skip EXTERNAL declarations — they declare subroutine/function
            # pointers, not typed variables. The param type is resolved by
            # step 3 (is_external → void*) in the param resolution below.
            if stmt.var_type == 'EXTERNAL':
                continue
            for sym in stmt.variables:
                vname = sym.name.lower()
                if not is_void_cpp_type(sym.cpp_type):
                    self._collect_cpp_type_decl(sym, stmt, gs, declared_types, vname, ctx)
                elif sym.fortran_type:
                    resolved = self._resolve_fortran_type_decl(sym, stmt, gs, ctx)
                    if resolved is not None:
                        declared_types[vname] = resolved
        return declared_types

    def _collect_cpp_type_decl(self, sym: HirSymbol, stmt: HirDeclaration,
                               gs: ScopedSymbolTable,
                               declared_types: Dict[str, CppType], vname: str,
                               ctx: Optional[PassContext] = None) -> None:
        """Record a symbol that already carries a C++ type (array-merge + wrap)."""
        dt = sym.cpp_type
        # ``_collect_declared_param_types`` only calls this for symbols whose
        # type is not void (``is_void_cpp_type`` is True for both None and the
        # ``void`` fundamental), so a None here means an untyped symbol that
        # reached this helper directly — nothing to record.
        if dt is None:
            return
        # Merge array attribute from the scope symbol when the type
        # statement itself carries no dimensions (spec-statement merge).
        #
        # The SCOPE symbol is also the one to ask about the DUMMY attribute:
        # a declaration's own ``HirSymbol`` records the type and dimensions,
        # but ``is_dummy`` is a property of the NAME in this unit's scope
        # (SymbolCollector records it there), so asking the declaration
        # answered "not a dummy" for every dummy.  That inverted
        # ``is_assumed_shape_decl`` — an ALLOCATABLE dummy then looked like a
        # local deferred-shape object and its lambda bound ``f2c::arr`` over
        # the slot, printing ``.deallocate()`` on a view that has none
        # (measured: gap_dg_allocatable_dummy_1's CONTAINS children; the
        # top-level form, whose dummy the scope resolved, was already right).
        _scope_sym = gs.get(vname)
        dims = getattr(sym, 'dimensions', [])
        is_arr = getattr(sym, 'is_array', False)
        if not (is_arr and dims):
            if (_scope_sym is not None and _scope_sym.is_array
                    and _scope_sym.dimensions):
                is_arr = True
                dims = _scope_sym.dimensions
        _attr_sym = _scope_sym if _scope_sym is not None else sym
        # Wrap scalar types in CppArrayType when the declaration has dims.
        if (is_arr and dims
                and not isinstance(dt, CppArrayType)):
            extents, lower_bounds, is_assumed, \
                is_assumed_shape_flag = array_layout(dims, gs)
            dt = CppArrayType(
                element_type=dt,
                extents=extents,
                lower_bounds=lower_bounds,
                is_assumed_size=is_assumed,
                is_assumed_shape=(is_assumed_shape_flag
                                  and is_assumed_shape_decl(_attr_sym)),
                is_assumed_rank=has_assumed_rank(dims))
        elif (isinstance(dt, CppArrayType) and dims
              and is_arr):
            if any(d.dim_expr == ":" or getattr(d, 'assumed_rank', False)
                   for d in dims) and is_assumed_shape_decl(_attr_sym):
                dt.is_assumed_shape = True
            if has_assumed_rank(dims):
                dt.is_assumed_rank = True
            if any(d.dim_expr == "*" for d in dims):
                dt.is_assumed_size = True
            lbs = []
            for d in dims:
                # A SYMBOLIC lower bound (``A(b:c)``) is an expression, not
                # the default 1.  Answering "1" here overwrote the bound
                # ``array_layout`` had already stated (measured:
                # gap_dg_bound_7).
                if d.lower is not None:
                    lbs.append(str(d.lower))
                elif getattr(d, 'lower_expr', None) is not None:
                    from src.hir.dim_expr import dim_bound_to_str as _dbs
                    lbs.append(_dbs(d.lower_expr, lambda n: n.lower()) or "1")
                else:
                    lbs.append("1")
            if lbs:
                dt.lower_bounds = lbs
            _new_extents = list(dt.extents)
            _changed = False
            for _ei, _ext in enumerate(_new_extents):
                _repl = gs.get(_ext.lower()) if _ext else None
                if _repl and _repl.cpp_name and _repl.cpp_name != _ext:
                    _new_extents[_ei] = _repl.cpp_name
                    _changed = True
            if _changed:
                dt = CppArrayType(
                    element_type=dt.element_type, extents=_new_extents,
                    lower_bounds=list(dt.lower_bounds),
                    is_assumed_size=dt.is_assumed_size,
                    is_assumed_shape=dt.is_assumed_shape,
                    is_assumed_rank=dt.is_assumed_rank,
                )
        declared_types[vname] = dt

    def _is_void_ptr_param(self, pname: str, gs_sym: Optional[HirSymbol],
                           gs: ScopedSymbolTable) -> bool:
        """True when a param is a procedure (EXTERNAL or called-as-function).

        Both resolve to void* via the ABI: an EXTERNAL declaration is a
        function pointer, and the unit's scope symbol records whether the
        param is called as a function inside this unit.
        """
        if gs_sym and gs_sym.is_external:
            return True
        # A PROCEDURE POINTER dummy (``procedure(iface), pointer :: p``)
        # crosses the ABI in the same opaque code-address slot a procedure
        # dummy uses — whether or not the unit happens to CALL through it
        # (``INTENT(OUT) :: p`` + ``p => abs`` never calls it, and the
        # implicit-typing fallback then declared the slot as a REAL).
        # Because it is a VARIABLE of the caller (F2018 5.3.16), the slot
        # carries the ADDRESS of that variable — recorded on the param so
        # the signature builder and the binder spell it one way
        # (``_resolve_one_param`` sets ``hp.is_proc_pointer``).
        if gs_sym is not None and getattr(gs_sym, 'is_proc_pointer', False):
            return True
        _cur = gs.lookup_current(pname) if gs else None
        return _cur is not None and getattr(_cur, 'used_as_function', False)

    def _resolve_array_param(self, pname: str, gs_sym: HirSymbol,
                             gs: ScopedSymbolTable,
                             ctx: PassContext) -> CppArrayType:
        """Resolve an array param declared with DIMENSION to its CppArrayType.

        ``gs_sym`` resolves against this unit's scope, so its dimensions are
        this unit's own DIMENSION declaration.
        """
        elem_type = gs_sym.cpp_type
        if isinstance(elem_type, CppArrayType):
            elem_type = elem_type.element_type
        if elem_type is None:
            elem_type = default_implicit_cpp_type(
                pname, ctx.int_width, ctx.real_width)
        local_dims = gs_sym.dimensions
        extents, lower_bounds, is_assumed, is_assumed_shape_flag = \
            array_layout(local_dims, gs)
        return CppArrayType(element_type=elem_type, extents=extents,
                            lower_bounds=lower_bounds,
                            is_assumed_size=is_assumed,
                            is_assumed_shape=is_assumed_shape_flag,
                            is_assumed_rank=has_assumed_rank(local_dims))

    def _resolve_one_param(self, hp: HirParam, gs: ScopedSymbolTable,
                           declared_types: Dict[str, CppType],
                           unit_implicit: Dict[str, Any],
                           ctx: PassContext) -> None:
        """Resolve one param via the declaration-priority chain."""
        pname = hp.name.lower()
        gs_sym = gs.get(pname)

        # The DUMMY's ALLOCATABLE/POINTER attributes, which decide argument
        # PRESENCE independently of the actual's state (F2018 15.5.2.12: the
        # absence rule applies only to a dummy that "does not have the
        # ALLOCATABLE or POINTER attribute").  Recorded here, where the
        # declaration is resolved, because the C++ type cannot answer it: an
        # assumed-shape ALLOCATABLE dummy and a plain assumed-shape one are
        # the same ``f2c::array<T,N,f2c::abi>`` object.
        if gs_sym is not None:
            hp.is_allocatable = bool(getattr(gs_sym, 'is_allocatable', False))
            hp.is_f90_pointer = bool(getattr(gs_sym, 'is_f90_pointer', False))

        # 0) ASSUMED RANK (``x(..)``, F2018 R825) decides the ABI by itself.
        # Such a dummy crosses as the RANK-ERASED descriptor whatever its
        # other attributes say: the rank/extents are the ACTUAL's, read at run
        # time from the header.  That overrides the owning-descriptor / pointer
        # wrapper below, whose object carries no shape (a POINTER array is
        # ``f2c::ptr_array<T>`` — flat, rank-1) and so cannot answer
        # ``rank(x)``/``lbound(x)`` at all.
        _dims = getattr(gs_sym, 'dimensions', None) if gs_sym else None
        if _dims and has_assumed_rank(_dims):
            _elem = getattr(gs_sym, 'cpp_type', None)
            if isinstance(_elem, CppArrayType):
                _elem = _elem.element_type
            if _elem is None or is_void_cpp_type(_elem):
                _elem = default_implicit_cpp_type(
                    pname, ctx.int_width, ctx.real_width)
            hp.cpp_type = CppArrayType(
                element_type=_elem, extents=[], lower_bounds=[],
                is_assumed_shape=True, is_assumed_rank=True,
                # A POINTER/ALLOCATABLE assumed-rank dummy is associated with
                # the caller's OBJECT itself and keeps its bounds (F2018
                # 15.5.5.2); every other assumed-rank dummy has its index
                # space fixed at 1.  Recorded here — the declaration is where
                # the attribute lives — so the call site states the descriptor
                # bounds from one authority.
                keeps_actual_bounds=bool(
                    getattr(gs_sym, 'is_f90_pointer', False)
                    or getattr(gs_sym, 'is_allocatable', False)))
            return

        # 1) Check explicit declaration in unit body (from HirDeclarations)
        dt = declared_types.get(pname)
        if dt is not None:
            hp.cpp_type = dt
            # Owning-descriptor override: the symbol table's cpp_type wins
            # for a scalar POINTER / ALLOCATABLE.  DeclResolutionPass rewrote
            # it to the type that OWNS the storage (``scalar_ptr<T>`` or the
            # character descriptor) while the declaration's own type
            # describes the ELEMENT — preferring the element leaves the dummy
            # declared as a bare value while the body's ALLOCATE/ALLOCATED/
            # ``%`` uses describe a descriptor.  Shared authority: the same
            # predicate the body-declaration path reads (src/hir/owning.py).
            _owning = owning_descriptor_type(gs_sym)
            if _owning is not None and not is_void_cpp_type(_owning):
                hp.cpp_type = _owning
            elif getattr(hp, 'is_polymorphic', False) \
                    and gs_sym is not None \
                    and not is_void_cpp_type(gs_sym.cpp_type):
                # A ``class(t)`` dummy: the declaration's type is the
                # declared one, but the DUMMY crosses the ABI as the
                # descriptor that also carries its dynamic type
                # (``DeclResolutionPass._wrap_polymorphic_types``, which is
                # the one place that type is decided).
                hp.cpp_type = gs_sym.cpp_type
            return

        # 2) Check global_symbols for array info (param declared with DIMENSION)
        if gs_sym and gs_sym.is_array and gs_sym.dimensions:
            hp.cpp_type = self._resolve_array_param(pname, gs_sym, gs, ctx)
            return

        # 3/4) EXTERNAL / called-as-function → void* (function pointer)
        if self._is_void_ptr_param(pname, gs_sym, gs):
            hp.cpp_type = CppFundamentalType("void", 0)
            # A procedure POINTER dummy is an OBJECT of the caller, so its
            # slot carries the address of that object (see HirParam).
            hp.is_proc_pointer = bool(
                gs_sym is not None
                and getattr(gs_sym, 'is_proc_pointer', False))
            return

        # 5) Check global_symbols for cpp_type (resolved against this unit's
        #    own scope, so a param never inherits another unit's array type)
        if gs_sym and not is_void_cpp_type(gs_sym.cpp_type):
            hp.cpp_type = gs_sym.cpp_type
            return

        # 6) Check implicit types
        imp_type = unit_implicit.get(pname)
        if imp_type is not None:
            hp.cpp_type = imp_type
            return

        # 7) Implicit typing: I-N → INTEGER, others → REAL
        hp.cpp_type = default_implicit_cpp_type(
            pname, ctx.int_width, ctx.real_width)

    def _resolve_unit_params(self, hu: HirUnit, file_id: str,
                             gs: ScopedSymbolTable,
                             impl_types: Dict[tuple, Dict[str, Any]],
                             ctx: PassContext) -> None:
        """Resolve cpp_type for all params of a single HirUnit."""
        declared_types = self._collect_declared_param_types(hu, gs, ctx)

        # ── Collect implicit types for this unit ──
        unit_implicit = impl_types.get((file_id, hu.name.lower()), {})

        # ── Resolve each param ──
        for hp in hu.params:
            self._resolve_one_param(hp, gs, declared_types, unit_implicit, ctx)

        # ── Resolve ENTRY params too ──
        # An ENTRY's dummies (e.g. the CHARACTER*8 KC added by
        # ENTRY A42K8(A,B,KC)) are declared in this same unit scope, so
        # the declaration-priority chain must resolve them too — otherwise
        # a caller cannot know to pass the hidden CHARACTER length slot
        # (NASTRAN-95 mis/bug.f: too few arguments to a42k8_).
        for entry in getattr(hu, 'entries', []):
            for hp in getattr(entry, 'params', []):
                self._resolve_one_param(hp, gs, declared_types,
                                        unit_implicit, ctx)
