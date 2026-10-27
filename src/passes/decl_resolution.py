"""
Declaration resolution pass.

Combines outputs of SymbolCollectorPass, TypeDeclPass, and ImplicitResolverPass
to write fully-resolved cpp_type, cpp_name, and init_value_str onto every
HirSymbol in ctx.global_symbols.

After this pass, _lower_hir_decl becomes a trivial CppVarDecl emitter.
"""

from __future__ import annotations
from typing import Any, Callable, Dict, Iterator, Optional, Set, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.symbol_table import ScopedSymbolTable
from src.cpp_ir.cpp_types import (
    is_void_cpp_type,
    CppFundamentalType, CppArrayType, CppStringType,
    CppTemplateType, CppNamedType, KIND_PTR_ARRAY, KIND_SCALAR_PTR,
    KIND_POLY, KIND_CLASS_DESC, char_kind_of,
)
from src.abi.mangle import safe_ident
from src.abi.names import F2C_INTEGER_CTOR
from src.hir.dim_expr import (
    dim_bound_to_str, array_layout, is_param_array, constant_extent,
    has_assumed_rank,
)
from src.hir.owning import is_assumed_shape_decl
from src.hir.type_renames import rename_table
from src.type_mapping import (
    ptr_array_type_name, scalar_ptr_type_name, fortran_char_type_name,
    fstring_view_type_name, class_desc_type_name, ptr_array_element_type,
    ptr_array_element_char_len_deferred,
)

def _ETR_SM(ctx: PassContext) -> Dict[str, Dict[str, Any]]:
    """The struct-member table, for a declaration's extent rendering.

    ``array_layout`` renders a bound that names a COMPONENT CHAIN
    (``a%b%c``) through ``struct_members``, which is the table
    ``ExprTypeResolutionPass`` types its own member references from.  Every
    declaration layout in this file must therefore pass the SAME table: a
    declaration rendered without it emits ``a.b.c`` even when ``b`` is a
    POINTER component that owes ``a->b.c`` (measured: gap_dg_generic_24).
    Built from the ctx on demand — the table is derived from
    ``ctx.struct_defs`` / ``ctx.external_struct_defs``, the two authorities,
    so there is nothing to cache and nothing to drift.
    """
    from src.hir.bindings import build_struct_member_types as _bsm
    return _bsm(ctx)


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


def _bound_call_resolver(iface_dims: Dict[str, list], iface_alias: Dict[str, str],
                         ctx: PassContext) -> Callable[[Any], Optional[str]]:
    """Render a USER function call that appears inside a DIMENSION BOUND.

    A specification expression may call a pure procedure (F2018 7.5.2 /
    8.5.8.2), and the value it computes is evaluated in the scope DECLARING
    the array: ``logical :: la(size(yoagly(size(ia_ik1))))``.  The procedure's
    own result extent is written in ITS scope over its dummies, so the answer
    is built the way every other cross-scope extent is — bind the actuals to
    the dummies and re-render the declared dims through the shared
    ``array_layout``.

    ``dim_bound_to_str`` holds no call authority and answers ``None`` for an
    unknown call; ``array_layout`` turns that into the literal extent ``0``,
    i.e. a ZERO-LENGTH array — silently wrong, and its size then propagates
    into every extent written from it (measured: gap_dg_mapping_1, whose
    ``character(tricky_helper(...))`` result came out one byte wide).

    ``iface_dims`` is the shared interface traversal
    (``src/hir/iface_result_shape.py``); a name it does not carry, or whose
    result is not rank 1, keeps the previous refusal rather than guessing.
    """
    from typing import Any as _A, Optional as _O

    def _lookup(n: str) -> Optional[str]:
        sym = ctx.global_symbols.get((n or '').lower()) if ctx.global_symbols else None
        return (sym.cpp_name or None) if sym is not None else None

    def resolve(call: _A) -> _O[str]:
        from src.hir.nodes import HirFunctionCall as _HFC
        if not isinstance(call, _HFC):
            return None
        name = (getattr(call, 'name', '') or '').lower()
        dims = iface_dims.get(name) if name else None
        if not dims or len(dims) != 1:
            return None
        # The caller's actuals, positionally bound to the body's dummies.
        # EVERY table here is keyed by the SPECIFIC, and the call site spells
        # the GENERIC, so the hop through ``generic_alias`` is what makes the
        # dummies reachable at all (``interface_param_types`` holds ``ugly``'s
        # and nothing for ``yoagly``).
        specific = iface_alias.get(name, name)
        from src.hir.iface_dummies import interface_param_types as _ipt
        entries = _ipt(getattr(ctx, 'hir_units', None) or []).get(specific)
        if not entries:
            return None
        # ``interface_param_types`` publishes TUPLES ``(dummy, type, rank,
        # optional, dims)`` in dummy order; the actuals bind positionally
        # (F2018 15.5.2.4), so the substitution is a positional zip.  This is
        # done here rather than through lowering's ``_callee_dummy_binding``
        # because that helper needs a LowerContext (it renders already-lowered
        # arguments), and a pass has none — the caller-scope rendering of an
        # actual is ``dim_bound_to_str``'s, the same function that renders
        # every other bound.
        raw_args = [a.expr if hasattr(a, 'expr') else a
                    for a in (getattr(call, 'args', None) or [])]
        bound: Dict[str, str] = {}
        for i, ent in enumerate(entries):
            dummy = str(ent[0] or '').lower()
            if not dummy or i >= len(raw_args):
                continue
            text = dim_bound_to_str(raw_args[i], _lookup,
                                    lambda n: is_param_array(ctx.global_symbols, n))
            if text:
                bound[dummy] = text

        def binder(n: str) -> Optional[str]:
            return bound.get((n or '').lower())

        from src.hir.dim_expr import array_layout as _al
        _ext, _lbs, _asum, _ashp = _al(dims, ctx.global_symbols,
                                       name_resolver=binder)
        if _asum or _ashp or not _ext or getattr(binder, 'declined', None):
            return None
        text = str(_ext[0]).strip()
        return text or None

    return resolve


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
                          "module_vars", "external_module_use", "hir_units",
                          "module_rename_map", "module_rename_owner",
                          "module_scope_keys", "proc_result_types",
                          "local_type_renames"}
    produces: Set[str] = {"global_symbols", "module_vars",
                          "external_module_use"}

    def _merge_type_decls(self, gs: ScopedSymbolTable, type_decls: dict,
                          implicit_types: Optional[dict] = None) -> None:
        """Merge TypeDeclPass outputs into each scope's HirSymbol.

        A DECLARED type outranks an IMPLICIT one.  ``implicit_types`` is the
        pass that GUESSED from the first letter (``src/passes/
        implicit_resolver.py``), and a name it typed may still be declared
        explicitly — a ``PROCEDURE(iface) :: f`` dummy is declared as a meta
        statement, so implicit typing saw a bare name and answered REAL off
        its letter, and the interface's result type then never reached the
        symbol (measured: a ``class(*), pointer`` function result called
        through the dummy with a REAL function-pointer signature).
        """
        # ── Merge type_decls into HirSymbol ──
        for (file_id, uname), decls in type_decls.items():
            gs.set_current_unit(uname, file_id=file_id or "")
            _implicit = (implicit_types or {}).get((file_id, uname), {})
            for vname, cpp_type in decls.items():
                sym = gs.get(vname)
                if sym:
                    # ``PROCEDURE(iface) :: p`` is a META statement, so the
                    # name has no explicit Fortran type for the implicit
                    # resolver to defer to — a bare name was typed by the
                    # first-letter rule (``f`` → REAL) and this declaration's
                    # own answer (a code address) was then dropped, leaving a
                    # REAL variable holding a ``void*`` (gap_dg_proc_ptr_comp_8:
                    # ``f = f_array(1)%f``).  A declaration that names a
                    # PROCEDURE entity states the STORAGE type, and it
                    # outranks any implicit guess about the name.
                    from src.hir.type_identity import is_procedure_cpp_type as _ipc
                    _explicit_proc = (
                        getattr(sym, 'is_proc_pointer', False)
                        and _ipc(cpp_type))
                    if cpp_type is not None and (
                            sym.cpp_type is None or vname in _implicit
                            or _explicit_proc):
                        sym.cpp_type = cpp_type
                    # else: cpp_type is None but sym has a type already
                    # (from SymbolCollectorPass) — keep existing type
                    if not sym.cpp_name:
                        sym.cpp_name = safe_ident(vname)

    def _merge_proc_result_types(self, gs: ScopedSymbolTable,
                                 proc_result_types: dict) -> None:
        """Record what a CALL through each PROCEDURE declaration returns.

        The symbol's own ``cpp_type`` is that entity's STORAGE — a code
        address — so the result type has nowhere else to live on it.  Both
        facts come from one declaration (TypeDeclPass reads them together),
        and a call through the name needs the second one to shape its cast.
        """
        for (file_id, uname), decls in proc_result_types.items():
            gs.set_current_unit(uname, file_id=file_id or "")
            for vname, res in decls.items():
                sym = gs.get(vname)
                if sym is not None and res is not None:
                    sym.proc_result_type = res
        gs.set_current_unit(None)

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

    def _resolve_type_aliases(self, gs: ScopedSymbolTable,
                              ctx: PassContext) -> None:
        """Rewrite a CppNamedType to the struct name its spelling is EMITTED
        under.

        A Fortran ``TYPE(name)`` and the C++ struct are not the same
        spelling in two situations, and both are decided by one map per
        scoping unit:

        * ``USE m, Alias => Original`` makes ``Alias`` another spelling of
          the same entity (F2018 11.2.2), and the struct is emitted under the
          DECLARED name — so a declaration written ``TYPE(Alias)`` holds a
          ``CppNamedType`` naming a struct no header defines.  The alias
          table is ``ctx.module_rename_map`` (produced by ModuleUsePass, the
          authority ``hir.proc_owner.resolve_rename`` reads for every other
          kind of reference), sliced by the symbol's own scope key.
        * A derived type's scope is its SCOPING UNIT (F2018 19.1), so one
          file may declare the same spelling in several units and mean
          several DIFFERENT types.  C++ has one global struct namespace, so
          all but the surviving definition are emitted under a name derived
          from their unit (``ctx.local_type_renames``, built by TypeDeclPass
          — the same map struct emission and every ``TYPE(name)`` reference
          inside that unit already read).  This pass is one of those
          references: the symbol's type was fixed by SymbolCollectorPass
          BEFORE any rename map existed, so without this rewrite the symbol
          names the SURVIVOR's struct, whose components need not include the
          ones ``TYPE(name)`` declared in this unit — the member lookup then
          misses and the expression stays untyped (H008 on
          gap_dg_alloc_comp_default_init_1 and gap_dg_pointer_array_11).

        The two compose in ONE direction — alias → declared spelling →
        emitted name — exactly as TypeDeclPass's ``_renames_for`` composes
        them for the declarations it scans.

        Only the DECLARED-type spelling is rewritten — a CppNamedType, at the
        symbol's top level or as an array's element — because that is the one
        place a type name reaches the emitted code without passing through
        ``resolve_rename``.
        """
        renames = getattr(ctx, 'module_rename_map', None) or {}
        local = getattr(ctx, 'local_type_renames', None) or {}
        if not renames and not local:
            return

        def _table(key: Any) -> Optional[Dict[str, str]]:
            # The composition itself is ``hir.type_renames.rename_table`` —
            # the one statement of alias → owning module's emitted spelling →
            # this unit's own collision rename, shared with TypeDeclPass and
            # ExprTypeResolutionPass (see that module).
            return rename_table(ctx, key) or None

        from src.abi.mangle import derived_type_name
        from src.type_mapping import ISO_C_POINTER_TYPE_NAMES as _ISO_C

        def _fix(t: Any, table: Dict[str, str]) -> Any:
            if isinstance(t, CppArrayType) and t.element_type is not None:
                new_elem = _fix(t.element_type, table)
                if new_elem is not t.element_type:
                    t.element_type = new_elem
                return t
            if isinstance(t, CppNamedType):
                # The table's key space is the emitted identifier (see
                # ``hir.type_renames.rename_table``): an alias spelling
                # written here translates into it, and a name that is
                # already an identifier passes through unchanged.
                orig = table.get(derived_type_name((t.name or "").lower()))
                if not orig:
                    return t
                if orig.upper() in _ISO_C:
                    # An ISO_C_BINDING pointer reached through an alias
                    # (``C_string_ptr => C_ptr``) denotes the same opaque C
                    # pointer ``TYPE(C_PTR)`` maps to — the mapping's own
                    # recognition list, so the two spellings cannot answer
                    # differently.
                    from src.cpp_ir.cpp_types import (CppPointerType,
                                                      CppFundamentalType)
                    return CppPointerType(
                        pointee_type=CppFundamentalType("void", 0))
                t.name = derived_type_name(orig)
            return t

        for key, _name, sym in gs.items_each_scope_keyed():
            table = _table(key)
            if table:
                sym.cpp_type = _fix(getattr(sym, 'cpp_type', None), table)
        # The HIR declaration carries its OWN HirSymbol snapshot, and the
        # declaration lowering reads THAT one (``_decl_resolve_cpp_type``
        # starts from ``sym.cpp_type``), so the two must be rewritten
        # together — one declaration, two snapshots (see the sibling note in
        # the array normalisation above).
        for hu, sym in self._iter_decl_symbols(ctx):
            table = _table((hu.file_id, (hu.name or "").lower()))
            if table:
                sym.cpp_type = _fix(getattr(sym, 'cpp_type', None), table)

    def _wrap_decl_array_snapshots(self, gs: ScopedSymbolTable,
                                   ctx: PassContext) -> None:
        """Give each HIR DECLARATION's own symbol the same array type.

        ONE DECLARATION, TWO SNAPSHOTS.  The scoped symbol table and the
        ``HirDeclaration``'s ``variables`` list hold two DIFFERENT
        ``HirSymbol`` objects for every declared name, and both are read: the
        table by every reference and by PARAMETER emission, the declaration
        by the declaration lowerer (``stmt_hir._decl_resolve_cpp_type`` starts
        from ``sym.cpp_type``).  ``_wrap_array_types`` writes the array
        wrapper to the TABLE only, so a declaration whose ``ast_to_hir``
        cpp_type was ``None`` — one written with an assumed LEN type
        parameter — kept a bare ELEMENT type while the table held the array.

        That is what a ``character(len=*), parameter :: names(2) = ...``
        reaches: ``CharLenResolutionPass`` gives it ``fstring<1>`` (the
        initializer's width) as a SCALAR type, ``is_array`` is set, and the
        declaration lowerer therefore saw a scalar.  The PARAMETER emitter
        then asked whether the initializer could fill a CONTAINER, was
        answered "that symbol is not an array", and emitted no declaration at
        all — every later reference named nothing (measured:
        gap_dg_pr83874's ``names2``/``names3``, "was not declared in this
        scope", beside a correctly declared ``names1``).

        The wrapper is built by the SAME ``array_layout`` call the table walk
        makes, so the two snapshots cannot disagree about the shape either.
        """
        for hu, sym in self._iter_decl_symbols(ctx):
            if not (getattr(sym, 'is_array', False)
                    and getattr(sym, 'dimensions', None)):
                continue
            if isinstance(getattr(sym, 'cpp_type', None), CppArrayType):
                continue
            gs.set_current_unit((hu.name or '').lower() or None,
                                file_id=hu.file_id or "")
            try:
                extents, lower_bounds, is_assumed, is_assumed_shape_flag = \
                    array_layout(sym.dimensions, gs,
                                 call_resolver=self._bc_resolver,
                                 struct_members=_ETR_SM(ctx))
            finally:
                gs.set_current_unit(None)
            elem = getattr(sym, 'cpp_type', None)
            if elem is None:
                continue
            sym.cpp_type = CppArrayType(
                element_type=elem, extents=extents,
                lower_bounds=lower_bounds,
                is_assumed_size=is_assumed,
                is_assumed_shape=(is_assumed_shape_flag
                                  and is_assumed_shape_decl(sym)),
                is_assumed_rank=has_assumed_rank(sym.dimensions))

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
        # A DIMENSION BOUND may call a pure procedure (F2018 7.5.2 / 8.5.8.2):
        # ``logical :: la(size(yoagly(size(ia_ik1))))`` states its extent as a
        # call whose result extent belongs to the CALLEE's declaration.  The
        # answer comes from the one shared traversal of interface bodies
        # (``src/hir/iface_result_shape.py``), which ArrayResultPass also
        # imports — this pass runs EARLIER (15 vs 21), so it cannot read that
        # pass's output.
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
                    # The struct-member table goes with the layout: a bound of
                    # the form ``a%b%c`` is a COMPONENT chain, and rendering it
                    # needs the declared type of each link — the same table
                    # ``_recompute_expr_extents`` below already passes.  Without
                    # it the chain's inner descriptor reach is unknown and the
                    # emit spells ``a.b.c`` for an ``a->b.c`` (measured:
                    # gap_dg_generic_24's ``integer :: neigh(ele_n%numbering%
                    # boundaries)`` with ``numbering`` a pointer component).
                    extents, lower_bounds, is_assumed, is_assumed_shape_flag = \
                        array_layout(sym.dimensions, gs,
                                     call_resolver=self._bc_resolver,
                                     struct_members=_ETR_SM(ctx))
                    sym.cpp_type = CppArrayType(element_type=sym.cpp_type, extents=extents,
                                                lower_bounds=lower_bounds,
                                                is_assumed_size=is_assumed,
                                                is_assumed_shape=(
                                                    is_assumed_shape_flag
                                                    and is_assumed_shape_decl(sym)),
                                                is_assumed_rank=has_assumed_rank(sym.dimensions))
                elif isinstance(sym.cpp_type, CppArrayType):
                    if has_assumed_rank(sym.dimensions) \
                            and not sym.cpp_type.is_assumed_rank:
                        # An ASSUMED-RANK declaration (``x(..)``, F2018 R825)
                        # states no extents at all: the rank is the ACTUAL's,
                        # read at run time from the descriptor header.  The
                        # declaration-derived type carried the parser's
                        # single ``..`` dimension as one placeholder extent,
                        # which every reader then answered as "rank 1"
                        # (measured: gap_dg_assumed_rank_18's ``rank(x)`` and
                        # the descriptor an assumed-rank actual crosses as).
                        # Marked on the SHARED object the declaration's own
                        # symbol holds, exactly as the branch below does for
                        # the extents.
                        sym.cpp_type.extents = []
                        sym.cpp_type.lower_bounds = []
                        sym.cpp_type.is_assumed_shape = True
                        sym.cpp_type.is_assumed_rank = True
                    # A `:` on a LOCAL ALLOCATABLE/POINTER is a DEFERRED shape
                    # (F2018 8.5.8.5), not an assumed one (8.5.8.3) — see
                    # ``is_assumed_shape_decl``.  Corrected IN PLACE: this
                    # object is shared with the HirDeclaration's own symbol,
                    # which is the side the declaration lowerer reads, so a
                    # copy would leave the declaration spelling the ABI
                    # descriptor.
                    if sym.cpp_type.is_assumed_shape:
                        sym.cpp_type.is_assumed_shape = is_assumed_shape_decl(sym)
                    is_assumed_shape = any(
                        d.dim_expr == ":" or getattr(d, 'assumed_rank', False)
                        for d in sym.dimensions) and is_assumed_shape_decl(sym)
                    is_assumed_size = any(d.dim_expr == "*" for d in sym.dimensions)
                    lbs = []
                    for d in sym.dimensions:
                        # A SYMBOLIC lower bound (``A(b:c)``) is an EXPRESSION,
                        # not the default 1: the bounds this branch compares
                        # against (and may write back) must state it, or the
                        # array_layout answer is overwritten with "1" and the
                        # declaration's lower bound is lost (measured:
                        # gap_dg_bound_7's ``integer :: soda(b:c, 3:4)``).
                        if d.lower is not None:
                            lbs.append(str(d.lower))
                        elif getattr(d, 'lower_expr', None) is not None:
                            from src.hir.dim_expr import dim_bound_to_str as _dbs
                            lbs.append(_dbs(d.lower_expr,
                                            lambda n: n.lower()) or "1")
                        else:
                            lbs.append("1")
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
                            array_layout(sym.dimensions, gs,
                                         call_resolver=self._bc_resolver,
                                         struct_members=_ETR_SM(ctx))
                        sym.cpp_type.extents = extents
                        sym.cpp_type.lower_bounds = lower_bounds
                        sym.cpp_type.is_assumed_size = is_assumed
                        sym.cpp_type.is_assumed_shape = (
                            is_assumed_shape_flag and is_assumed_shape_decl(sym))
                    elif is_assumed_shape != sym.cpp_type.is_assumed_shape \
                            or is_assumed_size != sym.cpp_type.is_assumed_size \
                            or (lbs and lbs != sym.cpp_type.lower_bounds):
                        sym.cpp_type = CppArrayType(
                            element_type=sym.cpp_type.element_type,
                            extents=list(sym.cpp_type.extents),
                            lower_bounds=lbs,
                            is_assumed_shape=is_assumed_shape,
                            is_assumed_size=is_assumed_size,
                            is_assumed_rank=sym.cpp_type.is_assumed_rank,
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
                # is correct and cheaper.  A MODULE-level array gets the same
                # answer as a local one, and through this same flag: the
                # module path used to be assumed to produce a descriptor by
                # itself, but it produces one only when the shape is a
                # compile-time ``farrs`` — a DEFERRED shape (this branch's
                # case, extents ``["0"]``) fell through to the emitter's raw
                # C-array branch and became ``T name[0]``, an object with no
                # ``resize``/``deallocate`` at all (measured:
                # gap_module_alloc_array_abs and its three siblings, plus
                # gap_module_save_init_and_alloc, all ``request for member
                # 'resize' in ... which is of non-class type``).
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
                # A CHARACTER element is not a discriminator either.  Its
                # element length IS a compile-time property of the element
                # type here — ``character(len=8), allocatable :: x(:)`` has
                # elements of ``fstring<8>``, whose size is the descriptor's
                # ``elem_len`` — so the descriptor states the same access the
                # ``f2c::arr`` container would.  Only the DEFERRED-length
                # form (``fstring<0>`` marker, runtime elem_len) was admitted
                # before, and the exclusion dropped every declared-length
                # ALLOCATABLE CHARACTER array to the emitter's raw C-array
                # branch: ``f2c::fstring<8> name[0]``, an object with no
                # ``resize``, ``deallocate`` or ``allocated`` at all, so the
                # module's own ALLOCATE did not even compile (measured:
                # gap_dg_arrayio_14's module ALLOCATABLE array, and
                # gap_assumed_len_alloc_char_array_dummy_writable's
                # ``gv_star``/``gv_const``).
                if (sym.is_array
                        and (sym.is_allocatable or sym.is_f90_pointer)
                        and not sym.is_dummy
                        and isinstance(sym.cpp_type, CppArrayType)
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
        # The DERIVED-TYPE tables a bound may need: an extent that names a
        # component of a derived-type dummy is a parent hop away when the
        # component is INHERITED (F2018 7.5.1), and the tables that answer
        # that are the same ones ExprTypeResolutionPass reads for an ordinary
        # reference — built here from their one producer rather than
        # re-derived, so a bound and an expression cannot disagree.
        from src.hir.bindings import build_struct_extends as _bse
        extends = _bse(ctx)
        from src.passes.expr_type_resolution import \
            ExprTypeResolutionPass as _ETR
        members = _ETR._build_struct_member_types(ctx)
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
                array_layout(dims, gs, extends_map=extends,
                             call_resolver=self._bc_resolver,
                             struct_members=members)
            ct = getattr(sym, 'cpp_type', None)
            if isinstance(ct, CppArrayType):
                ct.extents = extents
                ct.lower_bounds = lower_bounds
                ct.is_assumed_size = is_assumed
                ct.is_assumed_shape = (is_assumed_shape_flag
                                      and is_assumed_shape_decl(sym))
            elif ct is not None:
                sym.cpp_type = CppArrayType(
                    element_type=ct, extents=extents,
                    lower_bounds=lower_bounds,
                    is_assumed_size=is_assumed,
                    is_assumed_shape=(is_assumed_shape_flag
                                      and is_assumed_shape_decl(sym)),
                    is_assumed_rank=has_assumed_rank(dims))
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
                        array_layout(sym.dimensions, gs,
                                     struct_members=_ETR_SM(ctx))
                    sym.cpp_type = CppArrayType(
                        element_type=elem_type, extents=extents,
                        lower_bounds=lower_bounds, is_assumed_size=is_assumed,
                        is_assumed_shape=(is_assumed_shape_flag
                                          and is_assumed_shape_decl(sym)),
                        is_assumed_rank=has_assumed_rank(sym.dimensions))
        gs.set_current_unit(None)

    def _wrap_cray_pointee_types(self, gs: ScopedSymbolTable,
                                 ctx: PassContext) -> None:
        """Wrap array Cray pointees in CppArrayType (scalars untouched)."""
        # ── Cray pointee view type ──
        # Only wrap pointees with actual array dimensions as CppArrayType.
        # Scalar pointees (pointer(p,a) without dimensions) keep their original type.
        #
        # EVERY scope, not the merged ``gs.items()`` view: the pointee is
        # annotated per scope (``CrayPointerResolverPass`` keys its walk that
        # way), and the merged view answers with whichever scope merged last —
        # often a USE-imported or implicitly-typed copy that carries no
        # annotation, so the DECLARATION kept its inline-storage form while
        # the fixup bound it with ``set_ptr`` (measured: gap_dg_cray_pointers_5).
        # Same per-scope convention as ``_wrap_f90_pointer_types`` below.
        for _unit, vname, sym in gs.items_each_scope():
            if sym.is_cray_pointee and sym.cray_pointer_name:
                # Does the pointee state a REAL extent?  The one fold that
                # answers it is ``hir.cray`` — the same one the lowering's
                # declaration skip reads, so the type wrapped here and the
                # storage the body emits cannot disagree.  A pointee with no
                # real extent is a SCALAR view or a PROCEDURE, and neither
                # takes the array wrapper.
                from src.hir.cray import (
                    cray_pointee_states_real_extent as _cray_real_extent)
                if not _cray_real_extent(sym):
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
                        _const = constant_extent(d)
                        if _const is not None:
                            extents.append(str(_const))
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
                sym.cpp_type = CppArrayType(element_type=elem, extents=extents,
                                            is_cray_pointee=True)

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
                    # An ASSUMED-RANK POINTER dummy (``integer, pointer ::
                    # p(..)``) keeps the descriptor form: ``ptr_array<T>`` is
                    # flat and rank-1, so it answers neither ``rank(p)`` nor
                    # ``lbound(p)``, while the assumed-rank ABI is the
                    # descriptor (see ParamTypeResolutionPass).  Its
                    # dimensions stay recorded — the parameter pass reads the
                    # ``..`` marker from there.
                    if has_assumed_rank(sym.dimensions):
                        continue
                    # Array pointer — use ptr_array<T>
                    # Strip any array wrapper if present (keep element type)
                    elem = sym.cpp_type
                    if isinstance(sym.cpp_type, CppArrayType):
                        elem = sym.cpp_type.element_type
                        elem_str = type_to_string(elem)
                    if isinstance(elem, CppTemplateType) \
                            and elem.kind == KIND_POLY:
                        # ``class(*), pointer :: p(:)`` — the array
                        # descriptor carries the tag and the shape already
                        # (``runtime/f2c_class_desc.h``); ``ptr_array<poly>``
                        # would be a container of descriptor OBJECTS.
                        continue
                    if getattr(sym, 'is_polymorphic', False):
                        # ``class(t), pointer :: p(:)`` — the FINITE
                        # polymorphic array is the same tag-carrying array
                        # descriptor (F2018 7.3.2.2: one dynamic type for the
                        # whole array), so it must not be flattened into
                        # ``ptr_array<T>``, which states the DECLARED element
                        # type and nothing about the dynamic one — that
                        # flattening is exactly how a ``type is`` guard over a
                        # class array lost the tag.  The shape stays a
                        # ``CppArrayType``; ``_wrap_polymorphic_types`` below
                        # wraps its ELEMENT, which is what spells the
                        # descriptor.
                        continue
                    # A CHARACTER element whose LEN is a runtime value is
                    # stored as packed characters, not as an owning string
                    # object (see ``ptr_array_element_type``): the
                    # association's width is then the pointer's own fact.
                    _len_deferred = ptr_array_element_char_len_deferred(elem)
                    elem = ptr_array_element_type(elem)
                    elem_str = type_to_string(elem)
                    sym.cpp_type = CppTemplateType(
                        kind=KIND_PTR_ARRAY, name=ptr_array_type_name(elem_str),
                        element_type=elem,
                        char_len_deferred=_len_deferred,
                        # The DECLARED rank, recorded before it is cleared
                        # below: the C++ container spells no rank, and a
                        # Fortran-level question about the declared rank
                        # (SHAPE's length, RESHAPE's result rank) has no
                        # other structured answer.
                        rank=len(sym.dimensions or []))
                    # ptr_array is self-contained — prevent re-wrapping by lowering
                    sym.is_array = False
                    sym.dimensions = []
                elif isinstance(sym.cpp_type, CppTemplateType) \
                        and sym.cpp_type.kind == KIND_POLY:
                    # ``class(*), pointer`` — ``f2c::poly`` is its own
                    # descriptor (see ``_wrap_scalar_allocatable_types``).
                    # ``class(*)`` is polymorphic too, so this test comes
                    # FIRST: its dynamic type is already in that descriptor.
                    continue
                elif getattr(sym, 'is_polymorphic', False):
                    # ``class(t), pointer`` — the entity's DYNAMIC type may be
                    # any extension of ``t``, and that is what a SELECT TYPE
                    # guard asks of it, so the descriptor carries the tag
                    # beside the object (``runtime/f2c_class_desc.h``).  The
                    # association / ALLOCATE / nullify operations are the ones
                    # ``scalar_ptr`` already states.
                    sym.cpp_type = CppTemplateType(
                        kind=KIND_CLASS_DESC,
                        name=class_desc_type_name(elem_str),
                        element_type=sym.cpp_type)
                elif isinstance(sym.cpp_type, CppStringType):
                    # A CHARACTER POINTER (F2018 7.4.4.2/9.7.2).  The
                    # association carries the TARGET's address and a length —
                    # the target's for a deferred type parameter, the
                    # declaration's own otherwise (which the declaration
                    # fixes, see the lowering's ``set_len``).  ONE
                    # representation for both length kinds: a
                    # ``scalar_ptr<fstring<N>>`` OWNS its element, so
                    # ``p => a`` would have needed the target's address as an
                    # ``fstring<N>*`` (no conversion from a view, and a
                    # materialized copy is the opposite of an association).
                    # The (address, length) view is also the layout gfortran
                    # gives this descriptor across the ABI.
                    sym.cpp_type = CppStringType(
                        # A DECLARED length is kept on the type: it is the
                        # pointer's own LEN (the declaration fixes it), which
                        # the declaration lowering records with ``set_len``.
                        length=(sym.cpp_type.length
                                if isinstance(sym.cpp_type.length, int)
                                and not sym.cpp_type.deferred
                                and sym.cpp_type.length > 0 else 0),
                        deferred=sym.cpp_type.deferred,
                        pointer_view=True,
                        char_kind=char_kind_of(sym.cpp_type))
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
            if isinstance(sym.cpp_type, CppTemplateType) \
                    and sym.cpp_type.kind in (KIND_SCALAR_PTR,
                                              KIND_CLASS_DESC):
                # Already the descriptor — the wrap is IDEMPOTENT.  One
                # HirSymbol can be reachable from two scopes (the global
                # scope holds the module variable, and the using unit's scope
                # holds that same object after the USE binding), so this walk
                # sees it twice; wrapping again built
                # ``scalar_ptr<scalar_ptr<t>>`` and every member reference
                # through the object was then untyped (measured:
                # gap_dg_proc_ptr_comp_45's ``object%obs1_int``).
                continue
            if isinstance(sym.cpp_type, CppTemplateType) \
                    and sym.cpp_type.kind == KIND_POLY:
                # ``class(*)`` is ALREADY the descriptor that carries the
                # allocation state (``f2c::poly``: value, dynamic type and
                # CHARACTER length) — ``runtime/f2c_class_desc.h``.  Wrapping
                # it in ``scalar_ptr<f2c::poly>`` would put a second
                # descriptor around the one that knows its own dynamic type,
                # and the tag would be left behind on ALLOCATE/assignment.
                continue
            if getattr(sym, 'is_polymorphic', False):
                # ``class(t), allocatable`` — the same rule as the POINTER
                # branch above: the entity's DYNAMIC type is what a SELECT
                # TYPE guard reads, so the descriptor carries it
                # (``runtime/f2c_class_desc.h``).  Its two words are also the
                # native layout for this declaration (DWARF: 16 bytes).
                sym.cpp_type = CppTemplateType(
                    kind=KIND_CLASS_DESC,
                    name=class_desc_type_name(type_to_string(sym.cpp_type)),
                    element_type=sym.cpp_type)
                continue
            if isinstance(sym.cpp_type, CppStringType):
                # Deferred-length CHARACTER: the deferred marker IS the
                # allocatable-ness (CHARACTER(LEN=:) is legal only with
                # ALLOCATABLE or POINTER), so mark the type rather than
                # keeping a second list of names here — type_to_string then
                # renders the descriptor, and CharLenResolutionPass can ask
                # the type which objects own their storage.
                if sym.cpp_type.deferred:
                    if not sym.cpp_type.allocatable:
                        sym.cpp_type = CppStringType(
                            length=sym.cpp_type.length, deferred=True,
                            allocatable=True,
                            char_kind=char_kind_of(sym.cpp_type))
                    continue
                # A FIXED-length CHARACTER ALLOCATABLE (``character(len=3),
                # allocatable :: str``) is still a descriptor: it starts
                # UNALLOCATED (``allocated(str)`` is false, F2018 7.5.2), the
                # length is the declaration's, and ALLOCATE/DEALLOCATE/
                # ALLOCATED are its own state.  Left as a bare ``fstring<3>``
                # it was a value that always HAS storage, so ``allocated`` had
                # no overload for it at all (gap_dg_allocatable_scalar_8).
                #
                # The descriptor is ``f2c::fortran_char`` — the same object the
                # DEFERRED form above takes — never a ``scalar_ptr`` around the
                # value.  Two reasons, both about the LENGTH:
                #
                #   * a DUMMY may state it with a specification expression
                #     (``character(len=n), allocatable :: x``), and then the
                #     declared length is a RUN-TIME value.  ``scalar_ptr`` has
                #     no length field, so that dummy became
                #     ``scalar_ptr<fstring<0>>`` — a zero-width string — and
                #     every comparison/assignment through it read nothing
                #     (measured: gap_dg_allocatable_scalar_12's ``x /=
                #     '1bcde'`` firing against a correct actual);
                #   * the CALLER and the CALLEE of such a dummy must name the
                #     same object, because the actual crosses as the
                #     descriptor's address (F2018 15.5.2.4).  A ``len=5``
                #     local and a ``len=n`` dummy are two declarations of one
                #     association, so the representation cannot depend on which
                #     length THIS declaration happens to spell.
                #
                # The element length travels in the descriptor (``len_``),
                # which is what makes one layout serve both.
                sym.cpp_type = CppStringType(
                    length=sym.cpp_type.length, deferred=True,
                    allocatable=True,
                    char_kind=char_kind_of(sym.cpp_type))
                continue
            sym.cpp_type = CppTemplateType(
                kind=KIND_SCALAR_PTR,
                name=scalar_ptr_type_name(type_to_string(sym.cpp_type)),
                element_type=sym.cpp_type)

    def _wrap_polymorphic_types(self, gs: ScopedSymbolTable,
                                ctx: PassContext) -> None:
        """Give a FINITE POLYMORPHIC (``class(t)``) entity its tag-carrying type.

        A ``class(t)`` entity's DECLARED type is ``t``, but its DYNAMIC type
        may be ``t`` or any extension of it (F2018 7.3.2), and that is
        precisely what a SELECT TYPE guard asks (F2018 11.1.3.3).  The type
        that answers it is the descriptor: the object plus its dynamic-type
        token (``runtime/f2c_class_desc.h``).

        What is wrapped here is the entity whose declaration is polymorphic
        but whose attributes do not already select a descriptor: a DUMMY
        (``class(t) :: x`` — it crosses the ABI as the descriptor, so the
        callee observes the actual's dynamic type) and a plain polymorphic
        variable.  The POINTER and ALLOCATABLE forms are wrapped by the two
        passes above, which know the polymorphism from the same flag.

        One pass over the symbols, not one per consumer: the declaration
        (which emits the slot) and every use read this record.
        """
        from src.abi.types import type_to_string
        from src.cpp_ir.cpp_types import is_poly_cpp_type
        for _unit, vname, sym in gs.items_each_scope():
            if not getattr(sym, 'is_polymorphic', False):
                continue
            if not getattr(sym, 'is_dummy', False) \
                    and not (sym.is_array
                             and (getattr(sym, 'is_allocatable', False)
                                  or getattr(sym, 'is_f90_pointer', False))):
                # A plain ``class(t)`` VARIABLE, COMPONENT or function result
                # is polymorphic by declaration but its dynamic type is
                # ALWAYS the declared one — an extension can only get into a
                # POINTER, an ALLOCATABLE or a dummy (F2018 7.3.2.3), and the
                # three attributes are wrapped by the passes above.  Wrapping
                # a value as well would change its representation for a
                # distinction it cannot make.
                #
                # An ARRAY needs the same three attributes for the same
                # reason: ``class(t) :: x(2)`` (neither ALLOCATABLE, POINTER
                # nor a dummy) holds the declared dynamic type and keeps the
                # monomorphic container, while ``class(t), allocatable :: v(:)``
                # may hold an extension and must carry the tag.
                continue
            if sym.cpp_type is None or sym.is_cray_pointee:
                # A Cray pointee aliases storage its own fixup pass owns.
                continue
            if sym.is_array:
                # A FINITE POLYMORPHIC ARRAY (``class(t) :: v(:)``) is the
                # same tag-carrying array descriptor a ``class(*)`` array is
                # (``runtime/f2c_class_desc.h`` ``poly_array``): ONE tag for
                # the whole array, because every element of a polymorphic
                # array has the array's dynamic type (F2018 7.3.2.2).  What
                # the finite form adds is the DECLARED type — the type a
                # guard compares against and the type its components are
                # read through — so the ELEMENT carries the scalar
                # ``class_desc<t>`` and the array keeps its rank and shape.
                #
                # Wrapping the ELEMENT (rather than the array) is what keeps
                # ONE representation for both polymorphic forms: the spellers
                # (``abi.types.type_to_string``, the emitter's declaration
                # form) and the ABI's "this slot already IS the descriptor"
                # question all read the element, so a ``class(t)`` array and
                # a ``class(*)`` array name the same C++ object and differ
                # only in how much the type says about the tag.
                if not isinstance(sym.cpp_type, CppArrayType):
                    continue      # no shape yet — nothing to wrap
                _elem = sym.cpp_type.element_type
                if _elem is None \
                        or isinstance(_elem, CppStringType) \
                        or is_poly_cpp_type(_elem) \
                        or (isinstance(_elem, CppTemplateType)
                            and _elem.kind == KIND_CLASS_DESC):
                    continue
                # IN PLACE on the object the table and the declaration share
                # (``_wrap_array_types`` states the same rule): a replaced
                # CppArrayType would orphan the HirDeclaration's snapshot and
                # the declaration would keep spelling the monomorphic
                # container.
                sym.cpp_type.element_type = CppTemplateType(
                    kind=KIND_CLASS_DESC,
                    name=class_desc_type_name(type_to_string(_elem)),
                    element_type=_elem)
                continue
            if isinstance(sym.cpp_type, CppTemplateType) \
                    and sym.cpp_type.kind == KIND_CLASS_DESC:
                continue      # already wrapped (one symbol, two scopes)
            if isinstance(sym.cpp_type, CppStringType) \
                    or is_poly_cpp_type(sym.cpp_type):
                # ``class(*)`` has its own descriptor; a polymorphic
                # CHARACTER is not a derived type and carries no EXTENDS
                # chain to dispatch on.
                continue
            sym.cpp_type = CppTemplateType(
                kind=KIND_CLASS_DESC,
                name=class_desc_type_name(type_to_string(sym.cpp_type)),
                element_type=sym.cpp_type)
        self._wrap_polymorphic_decl_snapshots(ctx)

    def _wrap_polymorphic_decl_snapshots(self, ctx: PassContext) -> None:
        """Give each DECLARATION's own snapshot the polymorphic element type.

        ONE DECLARATION, TWO SNAPSHOTS — the same split
        ``_wrap_decl_array_snapshots`` states: the scoped symbol table and the
        ``HirDeclaration``'s variable list hold two ``HirSymbol`` objects, and
        the lowerer reads the DECLARATION's.  This pass records a
        polymorphic array's element type on the TABLE side, and
        ``_wrap_decl_array_snapshots`` ran BEFORE it (it must — it is what
        creates the array wrapper), so the declaration's snapshot kept a
        monomorphic element.  A call site reading the declaration (the call
        argument's declared type) then saw ``type(t)`` where the object is
        ``class(t)`` and could not state the dynamic type
        (measured: gap_dg_class_dummy_7's ``call sub2(a, n, ...)`` over a
        ``class(rec) :: a(*)`` dummy).
        """
        from src.abi.types import type_to_string
        from src.cpp_ir.cpp_types import is_poly_cpp_type, \
            CppTemplateType as _CT, KIND_CLASS_DESC as _KCD
        for _hu, sym in self._iter_decl_symbols(ctx):
            if not getattr(sym, 'is_polymorphic', False):
                continue
            if not getattr(sym, 'is_array', False):
                continue
            t = getattr(sym, 'cpp_type', None)
            if not isinstance(t, CppArrayType):
                continue
            el = t.element_type
            if el is None or isinstance(el, CppStringType) \
                    or is_poly_cpp_type(el) \
                    or (isinstance(el, _CT) and el.kind == _KCD):
                continue
            t.element_type = CppTemplateType(
                kind=KIND_CLASS_DESC,
                name=class_desc_type_name(type_to_string(el)),
                element_type=el)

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

        # A DIMENSION BOUND may call a pure procedure (F2018 7.5.2 / 8.5.8.2),
        # so every ``array_layout`` call below needs the one resolver that can
        # state such a call's result extent.  Built ONCE here: it is the same
        # answer at every site, and three independent constructions could
        # drift.  The interface traversal it reads is shared with
        # ArrayResultPass (``src/hir/iface_result_shape.py`` — AGENTS.md §8);
        # this pass runs at phase 2 step 15, that one at step 21, so neither
        # can read the other's published table.
        from src.hir.iface_result_shape import (
            interface_result_dims as _iface_result_dims)
        from src.hir.iface_result_shape import (
            interface_generic_alias as _iface_alias)
        self._bc_resolver = _bound_call_resolver(
            _iface_result_dims(getattr(ctx, 'hir_units', None) or []),
            _iface_alias(getattr(ctx, 'hir_units', None) or []), ctx)

        type_decls = ctx.type_decls or {}
        implicit_types = ctx.implicit_types or {}

        # ── Merge type_decls / implicit_types into HirSymbol ──
        self._merge_type_decls(gs, type_decls, implicit_types)
        self._merge_proc_result_types(gs, ctx.proc_result_types or {})
        self._merge_implicit_types(gs, implicit_types)

        # ── cpp_name + array type normalization ──
        self._resolve_type_aliases(gs, ctx)
        self._set_cpp_names(gs)
        self._fix_array_extent_names(gs)
        self._wrap_array_types(gs, ctx)
        # …and the SAME wrapper onto each declaration's own snapshot, which
        # the declaration lowerer reads instead of the table (see the
        # function's docstring).  Before ``_recompute_expr_extents``, so a
        # snapshot this wraps still gets its expression bounds recomputed.
        self._wrap_decl_array_snapshots(gs, ctx)
        self._recompute_expr_extents(ctx)
        self._wrap_untyped_arrays(gs, ctx)
        self._wrap_cray_pointee_types(gs, ctx)
        self._wrap_f90_pointer_types(gs, ctx)
        self._wrap_scalar_allocatable_types(gs)
        self._wrap_polymorphic_types(gs, ctx)
        # A FUNCTION's result IS the entity its own declaration names, so a
        # POINTER/ALLOCATABLE result takes the descriptor just wrapped — the
        # return type, the ``_ret_`` slot and the call sites all read
        # ``hu.return_type``, and leaving it at the AST-time element type
        # made them describe a value where the declaration describes a
        # descriptor (``RightOf => theNode%right`` ran ``bind_ptr`` on a
        # plain struct).
        self._sync_function_result_types(gs, ctx)
        # ModuleUsePass snapshotted module-variable types before this pass
        # resolved the authoritative array layout — refresh the snapshots so
        # lowering (which reads ``module_vars`` to emit module globals) sees
        # the same extents as the symbol table.
        self._sync_module_var_types(gs, ctx)
        self._fold_module_array_extents(gs, ctx)
        self._mark_local_inline_arrays(gs, ctx)
        self._mark_param_array_globals(gs)

        return PassResult.success(input_data)

    def _sync_function_result_types(self, gs: ScopedSymbolTable,
                                    ctx: PassContext) -> None:
        """Carry a FUNCTION result's descriptor onto ``hu.return_type``.

        The result variable's declaration is the authority for the result's
        C++ representation — the same declaration the body writes through.
        ``ast_to_hir`` resolved ``hu.return_type`` before any symbol existed,
        from the type-spec alone, so the POINTER/ALLOCATABLE attribute was
        not part of it.  Every consumer of the return type (``unit_signature``
        for both the definition and the header, ``_add_unit_return_var``, and
        the call site's expression type) reads that one field, so recording
        the wrapped descriptor here keeps them one answer.

        Both owning descriptors: a scalar POINTER/ALLOCATABLE result is
        ``scalar_ptr`` and an ARRAY pointer result is ``ptr_array`` — each is
        the object the result declaration names, and each is what the callee's
        ``_ret_`` slot and the caller's use of the reference must agree on.
        An array-VALUED result keeps the hidden-slot ABI (ArrayResultPass /
        ``is_array_ret``, whose body-local view IS named after the result), and
        a deferred-CHARACTER result keeps its caller-buffer descriptor
        (CharLenPass); neither is a by-value descriptor return.
        """
        from src.hir.nodes import HirUnitKind
        from src.cpp_ir.cpp_types import (CppTemplateType,
                                          KIND_PTR_ARRAY,
                                          is_scalar_descriptor_type)

        def visit(hu: Any) -> None:
            for child in getattr(hu, 'contains', []) or []:
                visit(child)
            if getattr(hu, 'kind', None) != HirUnitKind.FUNCTION:
                return
            rname = (getattr(hu, 'result_name', '') or hu.name or '').lower()
            if not rname:
                return
            sym = gs.lookup_in_unit(hu.name.lower(), rname,
                                    file_id=hu.file_id or "")
            if sym is None:
                return
            ct = getattr(sym, 'cpp_type', None)
            # "Is this object a descriptor the result names?" — asked of the
            # ONE predicate (``cpp_types.is_scalar_descriptor_type``) that
            # every other consumer of the same question reads, plus the ARRAY
            # descriptor it deliberately excludes (``ptr_array``: Fortran
            # passes an array by sequence association, so it has its own
            # class).  Restating the set here is how it drifted: the
            # deferred-length ALLOCATABLE CHARACTER descriptor
            # (``f2c::fortran_char``) and the fixed-length ALLOCATABLE one,
            # which the same declaration wraps onto the same object, were
            # both missing, so ``hu.return_type`` stayed the AST-time
            # ``fstring<N>`` VALUE while the result variable was a descriptor
            # — one declaration, two answers (measured:
            # gap_dg_allocatable_scalar_8, whose ``_ret_func_`` then had no
            # ``resize_alloc`` and whose ``ALLOCATED`` had no overload).
            if is_scalar_descriptor_type(ct) or (
                    isinstance(ct, CppTemplateType)
                    and ct.kind == KIND_PTR_ARRAY):
                hu.return_type = ct

        for hu in ctx.hir_units or []:
            visit(hu)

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
                from src.type_mapping import param_array_is_c_storage
                ct.is_c_array = param_array_is_c_storage(ct)

    @staticmethod
    def _unit_result_vars(hir_units: list) -> dict:
        """``{unit_name_lower: {result_variable_lower}}`` for every FUNCTION.

        The result variable is the RESULT clause's name, or the function's own
        name when the clause is absent (F2018 15.6.2.2).  A SUBROUTINE has
        none.  Walks CONTAINS as well — an internal function's result is as
        much a whole value as a top-level one's."""
        from src.hir.nodes import HirUnitKind
        out: dict = {}

        def _scan(hu: Any) -> None:
            if getattr(hu, 'kind', None) == HirUnitKind.FUNCTION and hu.name:
                rname = (getattr(hu, 'result_name', '') or hu.name).lower()
                out.setdefault(hu.name.lower(), set()).add(rname)
            for child in getattr(hu, 'contains', None) or []:
                _scan(child)

        for hu in hir_units or []:
            _scan(hu)
        return out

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
        # A function's ARRAY RESULT is read by its caller as a whole value
        # (F2018 15.5.2: the function result IS the value the reference
        # denotes), whether or not the body ever spells it — a body that only
        # writes elements and falls off the end still returns the array.  The
        # declaration is therefore never eligible for the inline-storage form,
        # and leaving it eligible gave the lambda one C++ type for the object
        # it declared and another for the value it returned
        # (measured: gap_dg_array_alloc_1's contained ``f``).
        for _uname, _rnames in self._unit_result_vars(
                getattr(ctx, 'hir_units', None) or []).items():
            whole.setdefault(_uname, set()).update(_rnames)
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
