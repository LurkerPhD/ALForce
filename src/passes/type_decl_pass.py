"""
TypeDeclPass — collect explicit type declarations per unit.

Populates ``ctx.type_decls``: {(file_id, unit_name): {var_name_lower: CppType}}
Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
import re
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult, flags_for_file
from src.cpp_ir.cpp_types import (
    CppType, CppArrayType, CppStringType,
    CppNamedType, char_kind_of, collect_named_type_names,
)
from src.cpp_ir.nodes import CppStructDef, CppStructBinding
from src.type_mapping import (
    fortran_to_cpp_type, TypeMappingFlags, derived_type_member_to_cpp_member,
)
from src.ast_nodes import FortranType
from src.hir.nodes import (
    HirDeclaration, HirStructureDef,
    HirInterfaceBlock, HirUnit,
)
from src.hir.type_renames import module_scope_keys, rename_table
from src.diagnostics import (
    DiagnosticCollector, E_CODEGEN_TYPE, SourceLocation,
)


def _is_array_symbol(sym: Any) -> bool:
    """Whether a named constant is an ARRAY rather than a scalar.

    The two spellings a declaration can carry: the HIR's ``is_array`` flag and
    a resolved ``CppArrayType``.  Both are asked because the flag is set by the
    declaration scan while the type is set by the resolution pass, and a
    constant's value table must skip an array whichever one has run —
    ``param_expr.seed_param_values_from_imports`` applies the same test to the
    same question for the USE-imported half.
    """
    from src.cpp_ir.cpp_types import CppArrayType
    return bool(getattr(sym, 'is_array', False)) or isinstance(
        getattr(sym, 'cpp_type', None), CppArrayType)


def _procedure_storage_type() -> CppType:
    """The C++ type of a PROCEDURE entity's STORAGE — a code address.

    ``procedure(iface) :: p`` declares an entity whose value is a procedure
    (F2018 8.5.2), and the ABI models a code address as the opaque pointer
    ``type_mapping.procedure_designator_cpp_type``.  This is the fallback for
    a declaration whose interface states no RESULT type (a SUBROUTINE
    interface, or a ``FUNCTION`` whose type is declared in the interface's
    body): the entity still has a well-defined value type, so leaving the
    symbol untyped was not "refusing to guess" — it made the name
    undeclarable and every reference to it fail the H008 gate.
    """
    from src.type_mapping import procedure_designator_cpp_type
    return procedure_designator_cpp_type()


def _procedure_interface_of(stmt: Any) -> tuple:
    """``(iface_name, type_spec_text)`` of a ``PROCEDURE(...)`` declaration.

    R1512 states the parenthesized part once, as a ``proc-interface``: an
    ``interface-name`` or a ``declaration-type-spec``.  Exactly one of the
    two answers is non-empty; the parser records which in the declaration's
    attribute list (``PROCEDURE(iface)`` / ``PROCEDURE_TYPE(spec)``), so
    every reader of that list asks here instead of scanning it again.
    """
    iface_name = ""
    type_spec = ""
    for attr in (getattr(stmt, 'attributes', None) or []):
        _a = str(attr).strip()
        _u = _a.upper()
        if _u.startswith("PROCEDURE_TYPE(") and _a.endswith(")"):
            type_spec = _a[len("PROCEDURE_TYPE("):-1].strip()
        elif _u.startswith("PROCEDURE(") and _a.endswith(")"):
            iface_name = _a[len("PROCEDURE("):-1].strip().lower()
    return iface_name, type_spec


class TypeDeclPass(Pass):
    """Collect explicit type declarations from all units."""

    name = "type-decl"
    description = "Collect explicit type declarations per unit"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "mixed_build", "module_vars",
                          "global_symbols", "module_proc_map",
                          "module_proc_members", "module_rename_map",
                          "module_rename_owner", "module_proc_imports"}
    produces: Set[str] = {"type_decls", "struct_defs", "interface_map",
                          "bind_c_interface_names", "bind_c_interface_params",
                          "bind_c_results", "proc_result_types",
                          "local_type_renames", "module_scope_keys"}

    # The diagnostic collector, created at construction rather than only in
    # ``run`` so a derivation entry point called on its own reports the same
    # way the pass does — the same pattern implicit_resolver / entry_expander /
    # lower_to_cppir use.
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._dc = DiagnosticCollector()
        # The USE-rename aliases of the unit being scanned, ``{local:
        # declared}`` — the same authority ``hir.proc_owner.resolve_rename``
        # reads, sliced per unit.  A ``TYPE(name)`` declaration may name an
        # alias (``use m, Alias => Original``); the struct the object holds
        # is declared under the ORIGINAL name, and every consumer of
        # ``ctx.type_decls`` keys the type by that name.  Held on the
        # instance because ``_decl_type_for`` answers at the deepest level,
        # where the enclosing unit is not a parameter (the same reason
        # ``_iface_return_types`` is).  Empty outside ``run``.
        self._unit_renames: Dict[str, str] = {}
        self._rename_map: Dict[Any, Dict[str, str]] = {}
        # The context the composition in ``hir.type_renames`` reads its three
        # authorities from (the USE-rename map, the collision map and the
        # owning-module map).  Held because ``_renames_for`` is also called
        # from derivation entry points that have no ctx parameter.
        self._ctx: Any = None

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        type_decls: Dict[tuple, Dict[str, Optional[CppType]]] = {}
        all_struct_defs: Dict[str, List[CppStructDef]] = {}
        interface_map: Dict[str, List[str]] = {}
        bind_c_names: Dict[str, str] = {}
        bind_c_params: Dict[str, list] = {}
        bind_c_results: Dict[str, str] = {}

        # ── Derived-type layout authority ──────────────────────────────
        # A struct that a module-level variable is typed by (directly or via
        # a nested derived-type member) is cross-unit shared: alforce emits
        # the variable as a ``f2c::fortran_array`` descriptor mirror whose
        # element stride is the NATIVE compiler's span, so the element
        # struct's field offsets must mirror the Fortran ABI regardless of
        # the session mode (a converted PROGRAM in the session does NOT make
        # the module variable native-owned — gap_derived_type_alloc_
        # component_layout).  Structs referenced only by unit-local
        # variables keep the session layout (ctx.mixed_build).
        abi_struct_names = self._module_var_struct_names(ctx)
        abi_struct_names = self._struct_nested_closure(ctx, abi_struct_names)

        # Interface result types are UNIT-scoped: ``PROCEDURE(IFACE) :: p``
        # may only name an interface declared in (or USE-imported by) its own
        # unit, so the map is rebuilt per unit and read by
        # ``_scan_hir_unit_decls`` below.  Keyed by interface PROCEDURE name
        # (the name in the ``LOGICAL FUNCTION <name>(...)`` head).
        self._iface_return_types: Dict[str, str] = {}
        # ``(file_id, unit) → {procedure name: RESULT CppType}`` — what a
        # CALL through a ``PROCEDURE`` declaration returns, published beside
        # the storage types those symbols carry (see
        # ``_procedure_result_type``).  DeclResolutionPass writes it onto the
        # symbol as ``proc_result_type``.
        proc_result_types: Dict[tuple, Dict[str, CppType]] = {}
        self._rename_map = ctx.module_rename_map or {}
        # Published before anything reads the rename composition: an alias
        # denotes the entity declared by the module it was IMPORTED FROM
        # (F2018 11.2.2), and that module's own collision renames are what
        # its references spell — so ``module_rename_owner`` (a module NAME)
        # must be resolvable to that module's scope key.
        ctx.module_scope_keys = module_scope_keys(ctx.hir_units)
        self._ctx = ctx
        # ── Colliding LOCAL derived-type names ─────────────────────────
        # A derived type's scope is its scoping unit (F2018 19.1), so one
        # file may declare the same spelling in two units and mean two
        # DIFFERENT types.  C++ has no such scope — every struct is emitted
        # at global scope into one header — so one of the two definitions
        # used to be dropped by ``_one_def_per_name`` and every reference in
        # the LOSING unit was then typed from the survivor's layout (H008
        # when the survivor has no such component, or silently the wrong
        # member otherwise).
        #
        # The answer is per UNIT, not per name: an alias is assigned to
        # every colliding name TOGETHER, for each unit that is not the
        # survivor, and both the definition and that unit's every
        # ``TYPE(name)`` reference read the same map (``_renames_for``).
        # Resolving names one at a time lets two units swap a pair half-way
        # and leaves a member referring to the other unit's layout — the
        # failure this supersedes.
        self._local_type_renames = self._build_local_type_renames(ctx)
        # Published: this is the ONE map from a colliding local type's
        # DECLARED spelling to the name its struct is emitted under, and every
        # consumer of a ``CppNamedType`` that came from a ``TYPE(name)``
        # reference needs it (DeclResolutionPass rewrites the symbol's type
        # through it — the symbol was typed by SymbolCollectorPass, before
        # this map existed).  Held on ``ctx`` for the same reason
        # ``module_rename_map`` is: a rename map is an authority, not a
        # re-derivation from the symbol table.
        ctx.local_type_renames = self._local_type_renames
        for hu in ctx.hir_units:
            self._iface_return_types = {}
            self._collect_iface_return_types(hu)
            file_flags = flags_for_file(ctx, hu.file_id)
            flags = TypeMappingFlags(int_width=file_flags.int_width,
                                     real_width=file_flags.real_width,
                                     compiler=file_flags.compiler,
                                     mixed_build=ctx.mixed_build)
            # The key is the SCOPE key — ``(file_id, lowercased unit name)``,
            # the convention every per-unit table in ``ctx`` carries and the
            # one ``ScopedSymbolTable`` keys its scopes by.  Reading the name
            # as written made the entry unreachable for a unit whose name the
            # parser uppercased (``_read_spaced_name`` returns the source
            # spelling in upper case): a separate module procedure's
            # ``procedure(iface) :: f`` declaration was then never merged into
            # its scope, and the procedure dummy stayed implicitly typed
            # (gap_dg_pure_formal_proc_4 — the actual was passed as an object
            # address instead of a code address).
            key = (hu.file_id, (hu.name or "").lower())
            declared = self._scan_hir_unit_decls(hu, flags,
                                                 proc_result_types)

            if declared:
                type_decls[key] = declared
            # …and each CONTAINS child under ITS OWN key.  A child is a unit
            # with a scope of its own, and DeclResolutionPass writes a
            # declaration into the scope of the unit that DECLARES the name
            # — the parent's scope does not contain a child's local, so the
            # parent's entry above cannot type it.  Most child locals are
            # typed by the HIR declaration itself and never notice; a
            # ``PROCEDURE(iface) :: x`` is a META statement with no Fortran
            # type, so this entry is the ONLY source of its code-address
            # type and the name was left undeclared in the generated C++
            # (measured: gap_dg_proc_ptr_5's ``x => hello``).
            for child in getattr(hu, 'contains', []):
                self._record_child_decls(child, type_decls, flags,
                                         proc_result_types)

            # Collect STRUCTURE/TYPE definitions per file.  The collector
            # registers each struct in ``all_struct_defs`` as it builds it
            # (see its docstring) — the same table this pass publishes as
            # ``ctx.struct_defs`` — so there is no second accumulation here.
            self._collect_hir_structs(hu, flags, abi_struct_names, ctx,
                                      all_struct_defs)

            # Collect INTERFACE blocks
            self._collect_hir_interfaces(hu, interface_map, bind_c_names,
                                         bind_c_params, bind_c_results,
                                         flags)

            # A BIND(C) procedure DEFINED in this file (not merely declared in
            # an INTERFACE block) is called through the same bare C symbol its
            # definition emits (``declared_symbol`` keeps the C name for it).
            # Registered here, at the one place that answers "which
            # procedures cross by the C ABI", so the call site and the
            # definition cannot disagree — the mismatch emitted
            # ``__foo_MOD_dummyc`` for a procedure defined as ``dummyc``.
            for _hu in [hu] + list(self._iter_contains_units(hu)):
                if _hu.is_bind_c and _hu.name:
                    bind_c_names.setdefault(_hu.name.lower(),
                                            _hu.bind_c_name or _hu.name.lower())

        ctx.type_decls = type_decls
        # Published already resolved: the scan above appends every unit's
        # definitions in scope order (which is what a member's default
        # initializer folds against), and the emitted struct name — the
        # identity every reader and every ``TYPE(x)`` reference uses — may
        # only be defined once, so the collision is settled here rather than
        # left for each reader (see ``_resolve_struct_name_collisions``).
        ctx.struct_defs = self._resolve_struct_name_collisions(all_struct_defs)
        ctx.interface_map = interface_map
        ctx.bind_c_interface_names = bind_c_names
        ctx.bind_c_interface_params = bind_c_params
        ctx.bind_c_results = bind_c_results
        ctx.proc_result_types = proc_result_types
        return PassResult.success(input_data, diagnostics=self._dc)

    @staticmethod
    def _build_local_type_renames(
            ctx: PassContext) -> Dict[tuple, Dict[str, str]]:
        """``{(file_id, unit): {declared name: emitted name}}`` for a file
        whose units declare one derived-type spelling more than once.

        A file with no such collision yields no entry at all, so a program
        that does not reuse a type name cannot be affected.

        The SURVIVOR is the definition the rest of the pipeline already
        folds by name — the LAST one the scan sees (``_one_def_per_name``
        keeps that one, and so do ``lower_to_cppir._build_struct_members``,
        ``hir.bindings`` and ``struct_ctor.struct_type_map``).  Every OTHER
        unit's definition takes an emitted name derived from the unit that
        declares it, and that unit's ``{declared: emitted}`` map is what its
        own references resolve through.
        """
        # The type definitions each unit declares, in scan order — the same
        # order ``_collect_hir_structs`` walks (``ctx.hir_units``, then each
        # unit's CONTAINS children depth first).
        def _units(hu: Any) -> Any:
            yield hu
            for child in getattr(hu, 'contains', []) or []:
                yield from _units(child)

        by_file: Dict[str, List[Tuple[tuple, List[str]]]] = {}
        for hu in ctx.hir_units:
            for u in _units(hu):
                names = [stmt.name.lower() for stmt in u.body
                         if isinstance(stmt, HirStructureDef) and stmt.name]
                if names:
                    key = (u.file_id, (u.name or "").lower())
                    by_file.setdefault(u.file_id, []).append((key, names))

        renames: Dict[tuple, Dict[str, str]] = {}
        for file_id, units in by_file.items():
            seen: Dict[str, List[tuple]] = {}
            for key, names in units:
                for n in names:
                    seen.setdefault(n, []).append(key)
            collide = {n for n, ks in seen.items() if len(ks) > 1}
            if not collide:
                continue
            # The survivor of each colliding name: the last unit that
            # declares it, matching the by-name folds above.
            survivor = {n: seen[n][-1] for n in collide}
            taken = {n for n in seen}
            for key, names in units:
                own = [n for n in names if n in collide and survivor[n] != key]
                if not own:
                    continue
                unit = key[1] or "unit"
                mapped = renames.setdefault(key, {})
                # Every colliding name of THIS unit is assigned together, so
                # the unit's members and its definitions stay in step.
                for n in sorted(own):
                    candidate = f"{n}_{unit}"
                    k = 0
                    while candidate in taken:
                        k += 1
                        candidate = f"{n}_{unit}_{k}"
                    taken.add(candidate)
                    mapped[n] = candidate

        # HOST ASSOCIATION (F2018 19.1 / 11.2.1): a derived type's scope is
        # its scoping unit, and a CONTAINS child sees its host's types — so a
        # child that declares no collision of its own still resolves the
        # host's colliding spelling to the HOST's emitted name.  Without this
        # the child's references fell through to the bare declared spelling,
        # which is the SURVIVOR's name: another unit's type of the same
        # spelling, structurally unrelated (measured: gap_dg_pr104908, where a
        # program's ``type vec`` with ``x(3)`` became ``vec_test`` and its
        # contained ``sub`` resolved ``class(vec)`` to the external ``sub2``'s
        # rank-2 ``vec``, so ``v(1)%x(k)`` indexed rank 2 with one subscript).
        #
        # The propagation runs down the SAME ``contains`` recursion the scan
        # above walked, so the host of each child is exact even when one file
        # hosts two same-named children — a name-keyed host lookup could not
        # tell them apart.
        #
        # A name the CHILD ITSELF declares is NOT inherited, whether or not it
        # carries a rename of its own: its own declaration is what its
        # references resolve to (and, when the child holds the survivor, that
        # declaration is precisely the one that did NOT get a rename — so the
        # host's entry for it names the host's object, which is the wrong
        # type inside this child; measured: gap_dg_alloc_comp_assign_4, whose
        # program declares ``type b`` and whose ``test_ab6`` declares its own
        # ``type b``, and inheriting the host's rename pointed the child's
        # ``type(b) :: bv`` at the program's struct).
        declared_by: Dict[tuple, set] = {}
        for hu in ctx.hir_units:
            for u in _units(hu):
                _names = {stmt.name.lower() for stmt in u.body
                          if isinstance(stmt, HirStructureDef) and stmt.name}
                if _names:
                    declared_by[(u.file_id, (u.name or "").lower())] = _names

        def _inherit(hu: Any, inherited: Dict[str, str]) -> None:
            key = (hu.file_id, (hu.name or "").lower())
            own = renames.get(key) or {}
            effective = {n: v for n, v in inherited.items()
                         if n not in (declared_by.get(key) or set())}
            effective.update(own)
            if effective and effective != own:
                renames[key] = effective
            for child in getattr(hu, 'contains', []) or []:
                _inherit(child, effective)

        for hu in ctx.hir_units:
            _inherit(hu, {})
        return renames

    def _renames_for(self, hu: Any) -> Dict[str, str]:
        """The renames in force while scanning *hu*.

        The composition — USE alias → the owning module's emitted spelling →
        this unit's own collision rename — is ``hir.type_renames.rename_table``,
        the ONE statement of it: ``DeclResolutionPass`` and
        ``ExprTypeResolutionPass`` ask the same question about a symbol and a
        constructor value, and three copies of the order is how they drift.
        """
        key = (hu.file_id, (hu.name or "").lower())
        ctx = self._ctx
        if ctx is None:
            # A derivation entry point called without ``run``: only the
            # collision half is reachable, which is what it is computing.
            return (getattr(self, '_local_type_renames', {}).get(key) or {})
        return rename_table(ctx, key)

    def _scalar_final_of(self, stmt: Any) -> str:
        """The final subroutine of *stmt* that applies ELEMENT BY ELEMENT.

        Delegated to ``src.hir.finalize.scalar_final_of``, the fold's own
        authority, because the lowering's dynamic-type finalization walks a
        dynamic array one element at a time and must ask the same question —
        and this layer may not import the lowering to reach it.
        """
        from src.hir.finalize import scalar_final_of
        return scalar_final_of(self._ctx, getattr(stmt, 'name', '') or '',
                               getattr(stmt, 'finals', None),
                               module=(getattr(stmt, 'module', '') or ''))

    def _array_finals_of(self, stmt: Any) -> List[Tuple[str, int]]:
        """The final subroutine of *stmt* that takes the WHOLE ARRAY.

        Delegated to ``src.hir.finalize.array_final_of`` — the rank-first half
        of F2018 7.5.6.2(1), which the dynamic-type finalizer must apply
        before its element-by-element fallback.
        """
        from src.hir.finalize import array_finals_of
        return array_finals_of(self._ctx, getattr(stmt, 'name', '') or '',
                               getattr(stmt, 'finals', None),
                               module=(getattr(stmt, 'module', '') or ''))

    def _emitted_struct_name(self, hu: Any, name: str) -> str:
        """The name *hu*'s definition of *name* is emitted under."""
        key = (hu.file_id, (hu.name or "").lower())
        return ((getattr(self, '_local_type_renames', {}).get(key) or {})
                .get((name or "").lower(), name))

    def _scan_hir_unit_decls(self, hu: HirUnit,
                             flags: TypeMappingFlags,
                             results: Optional[Dict[tuple, Dict[str, CppType]]] = None,
                             ) -> Dict[str, Optional[CppType]]:
        """Scan a HIR unit body for Declaration statements and build type map.

        A value may be ``None`` — a declaration with no Fortran type of its
        own (a bare ``DIMENSION`` or a meta statement) has no C++ type to
        contribute.  That entry is meaningful: it is what suppresses the
        child-unit merge below, so it must be stored rather than dropped.
        Both consumers already handle it (DeclResolutionPass keeps the
        symbol's existing type; ``collect_named_type_names`` ignores it).
        """
        declared: Dict[str, Optional[CppType]] = {}
        # What a call THROUGH each PROCEDURE declaration of this unit
        # RETURNS, keyed by the name it declares.  Published beside the
        # storage types because both come from the same declaration and only
        # one of them is the symbol's own ``cpp_type`` (see
        # ``_procedure_result_type``).
        result_type: Dict[str, CppType] = {}
        _saved_renames = self._unit_renames
        self._unit_renames = self._renames_for(hu)
        try:
            self._scan_hir_body(hu.body, declared, flags, result_type)
        finally:
            self._unit_renames = _saved_renames
        if results is not None and result_type:
            results[(hu.file_id, (hu.name or "").lower())] = result_type
        for child in getattr(hu, 'contains', []):
            child_decls = self._scan_hir_unit_decls(child, flags, results)
            for k, v in child_decls.items():
                if k not in declared:
                    declared[k] = v
        return declared

    def _record_child_decls(self, hu: HirUnit,
                            type_decls: Dict[tuple, Dict[str, Optional[CppType]]],
                            flags: TypeMappingFlags,
                            proc_result_types: Optional[
                                Dict[tuple, Dict[str, CppType]]] = None
                            ) -> None:
        """Record a CONTAINS child's declarations under the child's own key.

        ``_scan_hir_unit_decls`` already merges a child's names into its
        PARENT's entry (so the parent's own declarations still outrank a
        child's same-named one).  That entry is looked up in the PARENT's
        scope, which does not hold the child's locals, so it types nothing
        for them; the child's own key is what reaches the child's scope.
        """
        declared = self._scan_hir_unit_decls(hu, flags, proc_result_types)
        if declared:
            type_decls[(hu.file_id, (hu.name or "").lower())] = declared
        for child in getattr(hu, 'contains', []):
            self._record_child_decls(child, type_decls, flags,
                                     proc_result_types)

    def _scan_hir_body(self, body: List[Any],
                       declared: Dict[str, Optional[CppType]],
                       flags: TypeMappingFlags,
                       result_type: Dict[str, CppType],
                       ) -> None:
        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            var_type = stmt.var_type

            # Meta statements carry a keyword, not a Fortran type — except
            # DIMENSION, whose variables still register as array symbols
            # (with no type of their own; the type comes from a separate
            # type statement or implicit rules), and PROCEDURE, handled
            # separately below.
            #
            # ``PROCEDURE(iface) :: name`` (F2018 R1512): the declared names
            # take their result type from the named ABSTRACT INTERFACE, whose
            # ``LOGICAL FUNCTION ..._PROC_TYPE(...)`` head is the only place
            # that type is written down.  Nothing else types them, so a miss
            # here leaves the symbol with no type at all and every call
            # through it falls back to implicit REAL — a LOGICAL result lives
            # in EAX, an implicit-REAL call reads XMM0 (sgees.f:412).
            if var_type.upper() == "PROCEDURE":
                _iface_nm, _type_spec = _procedure_interface_of(stmt)
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if not vname:
                        continue
                    # The ENTITY's value is a code address (F2018 8.5.2) —
                    # always.  The interface's RESULT type is a different
                    # fact (what a call THROUGH the entity returns), and it
                    # is published separately (``ctx.iface_return_types``)
                    # so that ``dummy_is_procedure`` — which asks this
                    # symbol's type — still sees a procedure.  Typing the
                    # dummy with the result made every actual bound to it a
                    # plain scalar.
                    declared[vname] = _procedure_storage_type()
                    _rt = self._procedure_result_type(
                        _iface_nm, _type_spec, stmt, flags)
                    if _rt is not None:
                        result_type[vname] = _rt
                continue

            if stmt.is_meta and var_type != "DIMENSION":
                continue

            effective_vt = "" if var_type == "DIMENSION" else var_type
            has_explicit_type = effective_vt not in ("",)

            for sym in stmt.variables:
                vname = sym.name.lower()
                if not vname:
                    continue
                ft = sym.fortran_type \
                    if has_explicit_type and sym.fortran_type else effective_vt
                dims = sym.dimensions
                new_type = self._decl_type_for(
                    sym, ft, stmt.kind, stmt.length, flags,
                    length_deferred=bool(
                        getattr(stmt, 'length_deferred', False)))
                if dims and new_type is not None:
                    new_type = self._wrap_decl_dims(new_type, dims)
                self._merge_declared_type(
                    declared, vname, new_type, dims, has_explicit_type)

    def _procedure_result_type(self, iface_name: str, type_spec: str,
                               stmt: Any,
                               flags: TypeMappingFlags) -> Optional[CppType]:
        """What a CALL through this ``PROCEDURE`` declaration RETURNS.

        Two sources, and the declaration itself says which applies: a
        ``declaration-type-spec`` states the result in full (type keyword,
        kind and length — ``procedure(character(len=5)), pointer :: pp``),
        while an interface NAME defers to the abstract interface's head
        (``_procedure_decl_type``).  Neither is the ENTITY's own type — that
        is its storage, the opaque code address.
        """
        if type_spec:
            from src.ast_nodes import FortranType as _FT
            from src.type_mapping import fortran_to_cpp_type as _f2c
            _ft = _FT.from_decl(type_spec, getattr(stmt, 'kind', 0) or 0,
                                getattr(stmt, 'length', 0) or 0,
                                deferred=bool(getattr(stmt,
                                                      'length_deferred',
                                                      False)))
            return _f2c(_ft, flags)
        return self._procedure_decl_type(iface_name, flags)

    def _procedure_decl_type(self, iface_name: str,
                             flags: TypeMappingFlags) -> Optional[CppType]:
        """Result type of an abstract interface named by ``PROCEDURE(iface)``.

        The authority is ``TypeDeclPass._collect_hir_interfaces``'s
        ``proc_return_types`` map, built during this pass's ``run`` and
        keyed by the interface PROCEDURE's name.  A SUBROUTINE interface (and
        a bare ``FUNCTION`` whose type is declared in its own body) has no
        entry — None then, which leaves the symbol untyped rather than
        guessing.
        """
        if not iface_name:
            return None
        ft = (self._iface_return_types or {}).get(iface_name)
        if not ft:
            return None
        return self._decl_type_for_alias(ft, flags)

    def _decl_type_for_alias(self, ft: str,
                             flags: TypeMappingFlags) -> Optional[CppType]:
        """CppType for a bare Fortran type keyword (no kind/length)."""
        from src.type_mapping import FortranType, fortran_to_cpp_type
        ft_obj = FortranType.from_decl(ft, 0, 0)
        return fortran_to_cpp_type(ft_obj, flags)

    def _decl_type_for(self, sym: Any, ft: str, kind: Any, length: Any,
                       flags: TypeMappingFlags,
                       length_deferred: bool = False) -> Optional[CppType]:
        """Resolve one declaration variable's CppType from its Fortran type."""
        # ``is_assumed_char`` is set by CharLenPass (pass 20), i.e. AFTER this
        # pass (14), so it cannot answer for the declaration being typed here.
        # The DECLARATION states the same fact itself: ``ast_to_hir`` carries
        # ``CHARACTER*(*)`` as length ``-1`` (the ``LEN=*`` marker), which is
        # the HIR's own statement of an assumed length.  Reading only the
        # later flag typed every assumed-length dummy as a length-1 object;
        # that answer used to be inert because this entry was never looked up
        # in a child's scope, and recording children under their own keys
        # (``_record_child_decls``) made it live — a contained
        # ``character(len=*), intent(in) :: s`` then sized a concatenation
        # buffer ``1 + 1`` instead of ``len(s) + len(s)``
        # (measured: gap_char_func_result_name_in_body, ifort configs).
        cl = bool(getattr(sym, 'is_assumed_char', False)) or length == -1
        if not ft:
            return None
        if ft.startswith("CHARACTER"):
            # ``CHARACTER(LEN=:)`` states a LENGTH type parameter with no
            # compile-time value — the ALLOCATE's type-spec establishes it
            # (F2018 9.7.1.2) — so the C++ type has to carry the DEFERRED
            # marker.  The numeric ``length`` cannot say so: 0 is also what
            # a bare ``CHARACTER`` and an explicit ``CHARACTER(LEN=0)``
            # mean, and this pass re-derives the element type from that
            # number alone.  The declaration's own ``length_deferred`` is
            # the only place the fact lives, so read it HERE rather than
            # letting the information stop at the statement.
            # (measured: a ``character(len=:), pointer :: p(:)`` dummy came
            # out as length 1, so its ``ptr_array`` element was
            # ``fstring<1>`` and binding a deferred-length target to it did
            # not compile — gap_dg_pr113956, gap_dg_pr67740.)
            _ck = char_kind_of(sym.cpp_type)
            if length_deferred:
                return CppStringType(length=0, deferred=True, char_kind=_ck)
            char_len = sym.cpp_type.length \
                if hasattr(sym.cpp_type, 'length') else (0 if cl else 1)
            # The CHARACTER KIND type parameter rides along with the length.
            if isinstance(char_len, int) and char_len > 0:
                return CppStringType(length=char_len, char_kind=_ck)
            return CppStringType(length=0, char_kind=_ck)
        if ft.upper().startswith("TYPE(") and ft.upper().endswith(")"):
            # Derived-type reference: the C++ struct name comes from the ABI
            # authority, matching the HirStructureDef name emitted for the type.
            #
            # A name reached through a USE-rename alias denotes the DECLARED
            # type (F2018 11.2.2: the alias is the same entity), and the
            # struct definition is emitted under the declared name — so the
            # alias must be resolved before the ABI spelling is taken
            # (measured: gap_dg_allocate_with_mold_1's
            # ``UnstructuredGridImageForm => UnstructuredGridImageSiloForm``
            # left the variable typed by a struct no header defines).
            from src.abi.mangle import derived_type_name
            _tname = ft[5:-1].strip().lower()
            # The rename table's key space is the emitted IDENTIFIER (see
            # ``hir.type_renames.rename_table``), so the spelling the source
            # wrote is translated before the lookup.  Without it a type whose
            # name takes the C++ escape (``struct`` -> ``struct_``) never
            # matched its own collision entry, and the declaration kept the
            # SURVIVOR's struct (measured: gap_dg_alloc_comp_bounds_1).
            _tname = (self._unit_renames or {}).get(derived_type_name(_tname),
                                                    _tname)
            # An alias may denote one of ISO_C_BINDING's pointer types
            # (``C_string_ptr => C_ptr``), which are TYPE(...) in the source
            # but the opaque C pointer in C++ — the same mapping this pass
            # and the symbol collector already apply to the unaliased
            # spelling (``ISO_C_POINTER_TYPE_NAMES`` is that mapping's own
            # list, never a second one).
            from src.type_mapping import ISO_C_POINTER_TYPE_NAMES as _ISO_C
            if _tname.upper() in _ISO_C:
                from src.cpp_ir.cpp_types import (CppPointerType,
                                                  CppFundamentalType)
                return CppPointerType(
                    pointee_type=CppFundamentalType("void", 0))
            if _tname == "*":
                # TYPE(*) — the ASSUMED-TYPE spec (F2018 R703): a placeholder
                # element (see ``assumed_type_element_type``).
                from src.type_mapping import assumed_type_element_type
                return assumed_type_element_type()
            return CppNamedType(name=derived_type_name(_tname))
        ft_obj = FortranType.from_decl(ft, kind, length if not cl else -1)
        return fortran_to_cpp_type(ft_obj, flags)

    @staticmethod
    def _wrap_decl_dims(new_type: CppType, dims: List[Any]) -> CppType:
        """Wrap a scalar CppType in a CppArrayType from dimension info.

        ``d.dim_expr`` is the symbolic *upper-bound* expression when
        ``d.upper`` is unset (e.g. ``A(0:meldts-1)`` → dim_expr ``meldts-1``);
        the extent is the bound difference plus one, ``(upper)-(lower)+1``
        (F2018 8.5.8.3), matching ``_array_layout`` in decl_resolution/
        param_resolution — never the raw upper expression alone.
        """
        ext_strs = []
        lb_strs = []
        is_assumed = False
        from src.hir.dim_expr import constant_extent as _const_extent
        for d in dims:
            # A dimension whose bounds are both compile-time constants has
            # ONE extent (F2018 5.3.8.3): ``max(ub - lb + 1, 0)`` — an upper
            # bound below the lower one leaves an EMPTY range, never a
            # negative count.  ``INTEGER, PARAMETER :: a(-1)`` is the
            # dimension ``1:-1``, a zero-sized constant array; the raw
            # difference emitted ``static f2c_i4 a[-1] = 1`` and the C++
            # compiler rejected the file (gap_dg_shape_11).
            _const = _const_extent(d)
            if _const is not None:
                ext_strs.append(str(_const))
                lb_strs.append(str(d.lower) if d.lower is not None else "1")
                continue
            ub = str(d.upper) if d.upper is not None \
                else (d.dim_expr if d.dim_expr else "0")
            lb = str(d.lower) if d.lower is not None else "1"
            # A SYMBOLIC lower bound (``A(b:c)``) is ``lower_expr``, and the
            # extent is the bound difference plus one — dropping it declared
            # the extent as the upper bound alone, so a run-time ``b > c``
            # produced a negative size (measured: gap_dg_bound_7).
            _lb_expr_s: Optional[str] = None
            _lo_e = getattr(d, 'lower_expr', None)
            if d.lower is None and _lo_e is not None:
                from src.hir.dim_expr import dim_bound_to_str as _dbs
                _lb_expr_s = _dbs(_lo_e, lambda n: n.lower())
                if _lb_expr_s is not None:
                    lb = _lb_expr_s
            if d.upper is None and _lb_expr_s is not None:
                dim_name = (d.dim_expr or "0")
                ext_strs.append(f"({dim_name.lower()})-({lb})+1")
            elif d.upper is None and d.dim_expr and lb != "1":
                # Symbolic upper expression with non-1 lower bound:
                # extent = (upper_expr) - (lb) + 1.
                ext_strs.append(f"({ub.lower()})-({lb})+1")
            else:
                ext_strs.append(ub.lower())
            lb_strs.append(lb)
            if d.upper is None and (not d.dim_expr or d.dim_expr == "*"):
                is_assumed = True
        return CppArrayType(element_type=new_type, extents=ext_strs,
                            lower_bounds=lb_strs, is_assumed_size=is_assumed)

    def _merge_declared_type(self, declared: Dict[str, Optional[CppType]],
                             vname: str, new_type: Optional[CppType],
                             dims: List[Any],
                             has_explicit_type: bool) -> None:
        """Merge a computed type into the declared map (array wraps/updates)."""
        existing = declared.get(vname)
        if existing is None:
            declared[vname] = new_type
            return
        if new_type is None:
            return
        if not has_explicit_type and isinstance(new_type, CppArrayType):
            if not isinstance(existing, CppArrayType) and dims:
                ext_info = []
                for d in dims:
                    ub = str(d.upper) if d.upper is not None \
                        else (d.dim_expr if d.dim_expr else "0")
                    lb = str(d.lower) if d.lower is not None else "1"
                    if d.upper is None and d.dim_expr and lb != "1":
                        # Symbolic upper with non-1 lower: same
                        # (upper)-(lower)+1 rule as _wrap_decl_dims.
                        ub = f"({ub})-({lb})+1"
                    ext_info.append(
                        (ub.lower(), lb, d.upper is None and not d.dim_expr))
                declared[vname] = CppArrayType(
                    element_type=existing,
                    extents=[ei[0] for ei in ext_info],
                    lower_bounds=[ei[1] for ei in ext_info],
                    is_assumed_size=any(ei[2] for ei in ext_info),
                )
        elif has_explicit_type and isinstance(existing, CppArrayType) \
                and not dims:
            pass
        elif has_explicit_type:
            declared[vname] = new_type

    def _collect_hir_structs(self, hu: HirUnit, flags: TypeMappingFlags,
                             abi_struct_names: Set[str],
                             ctx: Optional[PassContext] = None,
                             into: Optional[Dict[str, List[CppStructDef]]] = None
                             ) -> List[CppStructDef]:
        """Scan a HIR unit for Structure/Type definitions and produce CppStructDef nodes.

        ``abi_struct_names`` are structs typed by module-level variables
        (cross-unit shared, see run()): their layout must mirror the Fortran
        ABI even when the session converted a PROGRAM, so they are mapped
        with ``mixed_build=True``.  All other structs keep the session
        layout (``flags.mixed_build``).

        ``into`` is the accumulated ``{file_id: [CppStructDef, ...]}``
        authority this pass publishes as ``ctx.struct_defs``.  Each struct is
        registered there AS IT IS BUILT, because a member's default
        initializer may BE a structure constructor of an earlier type
        (``type(a) :: acomp = a(5)``, F2018 7.5.4.2) and the fold needs that
        type's components.  Fortran already requires a type to be defined
        before it is referenced in the same scoping unit, so build order is
        exactly the visibility order — the same table therefore answers
        "which structs are visible here?" without a second index.
        """
        result = []
        # This unit's USE-rename aliases: a member's ``TYPE(alias)`` denotes
        # the DECLARED type (F2018 11.2.2), and the rename map is per unit.
        # The declaration half of this pass switches it the same way in
        # ``_scan_hir_unit_decls``.
        _saved_renames = self._unit_renames
        self._unit_renames = self._renames_for(hu)
        # The constant table a member's default initializer folds against —
        # built from the in-scope named constants ``_bound_resolver`` reads,
        # once per unit (it depends on the unit's scope, not on a type).
        param_values = self._member_init_param_values(ctx, hu, flags)
        # The SAME scope in expression form: a constant's value is its
        # declaration, and the rendered table above cannot state a COMPONENT
        # of a constant whose value is an aggregate (see ``_render_init``).
        const_inits = self._member_init_constant_inits(ctx, hu)
        for stmt in hu.body:
            if not isinstance(stmt, HirStructureDef):
                continue
            sflags = flags
            if (not flags.mixed_build and stmt.name
                    and stmt.name.lower() in abi_struct_names):
                sflags = TypeMappingFlags(int_width=flags.int_width,
                                          real_width=flags.real_width,
                                          compiler=flags.compiler,
                                          mixed_build=True)
            # A member bound may be a PARAMETER symbol (`real :: a(1:n)`),
            # which must fold to its value here: the struct is emitted into a
            # header where `n` is not in scope (F14).  ``hu`` supplies the
            # unit's own PARAMETER declarations, which are not in the symbol
            # table at this pass (see _bound_resolver).
            resolve_bound = self._bound_resolver(ctx, hu)
            resolve_proc_init = self._proc_init_resolver(ctx, hu)

            def _diagnose(mname: str, detail: Any,
                          loc: Any = None,
                          _s: Any = stmt, _hu: Any = hu) -> None:
                # Something in the member's shape is not known at translation
                # time: either a dimension bound that did not fold, or a
                # default initializer that is not a constant expression this
                # layer can render.  The struct is emitted into a header, so
                # the symbolic form would reference a name that is not in
                # scope there, and an absent initializer would leave the
                # component holding a different value than the source
                # declares.  Both are ERRORS, not warnings (Compiler
                # Invariant 8 — never add a silent default for an unresolved
                # reference): a warning would let the pipeline report
                # "0 error(s)" for a translation that cannot compile or that
                # silently computes something else.
                #
                # The location is what makes it actionable: the emit step
                # fails the AFFECTED source file when a diagnostic carries
                # one, instead of writing a .cpp that cannot build — or, for
                # a dropped initializer, one that computes the wrong thing.
                # A member's own declaration is the nearest truthful location
                # when the shape itself did not carry one (the HIR keeps a
                # source position only where the parser stamped one).
                if loc is None or not getattr(loc, 'file', ''):
                    loc = SourceLocation(
                        file=getattr(_hu, 'source_file', '') or '')
                self._dc.error(
                    E_CODEGEN_TYPE,
                    f"cannot resolve member '{mname}' of derived type "
                    f"'{_s.name}': {detail}; the struct is emitted into a "
                    f"header where a name it depends on is not in scope",
                    loc)

            # ``derived_type_member_to_cpp_member`` returns None for a
            # member it reported and deliberately DROPPED (an extent bound
            # that cannot be folded in a header scope) — a non-member must
            # never reach CppStructDef.members.
            from src.hir.struct_ctor import struct_type_map
            # The structs visible to THIS type's members: the shared
            # authority over the table this pass is building (see ``into``).
            visible_structs = struct_type_map(into)

            def _render_init(minit: Any, cpp_elem: Any,
                             _pv: Dict[str, str] = param_values,
                             _inits: Dict[str, Any] = const_inits,
                             _st: Any = visible_structs,
                             _fl: TypeMappingFlags = sflags
                             ) -> Optional[str]:
                # The member's default initializer, rendered by the ONE
                # constant-expression authority — the same call a PARAMETER
                # declaration's value goes through, so ``integer :: m = n``
                # and ``integer, parameter :: p = n`` cannot fold
                # differently.  The scope is this unit's constant table plus
                # the structs defined before this type; ``cpp_elem`` is the
                # component's own type, which the fold needs for the
                # declaration-relative questions (KIND, a MODEL inquiry on a
                # default-kind literal).
                from src.param_expr import (inline_named_constants,
                                            resolve_hir_param_expr)
                rendered = resolve_hir_param_expr(minit, _pv,
                                                  target_cpp_type=cpp_elem,
                                                  struct_types=_st, flags=_fl)
                if rendered is not None:
                    return rendered
                # The table above holds each constant's RENDERED SCALAR text,
                # which cannot answer a COMPONENT of a constant whose value is
                # an aggregate: ``integer :: stat = toml_stat%fatal`` with
                # ``type(enum_stat), parameter :: toml_stat = enum_stat()``.
                # The value of that designator is ``enum_stat()``'s ``fatal``
                # component (F2018 19.3.1 makes the constant's value its
                # declaration, 7.5.10.2 makes the component's value the
                # constructor's), so the named constants in THIS unit's scope
                # are substituted first and the same fold is asked again — the
                # fold's own reduction rule (``inline_named_constants``), not a
                # second folder.  Only reached where the fold reported nothing,
                # so no initializer that renders today can change.
                reduced = inline_named_constants(minit, _inits)
                if reduced is None or reduced == minit:
                    return None
                return resolve_hir_param_expr(reduced, _pv,
                                              target_cpp_type=cpp_elem,
                                              struct_types=_st, flags=_fl)

            from src.hir.nodes import is_null_init, proc_init_name

            def _resolve_type_name(tname: str,
                                   _r: Dict[str, str] = self._unit_renames
                                   or {}) -> str:
                return _r.get(tname, tname)

            members = [
                cpp_member
                for cpp_member in (
                    derived_type_member_to_cpp_member(
                        m, sflags, resolve_bound, diagnose=_diagnose,
                        resolve_proc_init=resolve_proc_init,
                        render_init=_render_init,
                        # The two ``proc-component-init`` forms (F2018 R742),
                        # CLASSIFIED here — the layer holding the HIR node —
                        # and handed over as plain data, so the C++ side needs
                        # no Fortran knowledge to build the member.
                        proc_null_init=is_null_init(m.initial_value),
                        proc_default_name=proc_init_name(m.initial_value),
                        # A member's ``TYPE(alias)`` denotes the DECLARED type
                        # (F2018 11.2.2), the same answer the declaration path
                        # takes a few hundred lines above; without it the
                        # header declared a member of a struct no header
                        # defines.
                        resolve_type_name=_resolve_type_name)
                    for m in stmt.members)
                if cpp_member is not None
            ]
            #: The WHOLE-ARRAY final, and its rank — F2018 7.5.6.2(1)(1)
            #: selects by rank BEFORE the elemental fallback, so the
            #: dynamic-type finalizer needs both halves recorded.
            _array_fins = self._array_finals_of(stmt)
            cpp_struct = CppStructDef(
                name=self._emitted_struct_name(hu, stmt.name),
                members=members,
                extends=getattr(stmt, 'extends', '') or '',
                module=getattr(stmt, 'module', '') or '',
                finals=[str(f).lower()
                        for f in (getattr(stmt, 'finals', None) or [])],
                # The final that applies ELEMENT BY ELEMENT (F2018 7.5.3.2):
                # a scalar dummy or an ELEMENTAL one.  Chosen here because the
                # callee signatures that answer rank/elemental live in this
                # layer's ctx; the emitter only states the winner.  A rank-N
                # final is not eligible — the runtime's dynamic-type walk
                # finalizes one element at a time.
                scalar_final=self._scalar_final_of(stmt),
                scalar_final_module=(getattr(stmt, 'module', '') or ''),
                array_finals=list(_array_fins),
                array_finals_module=(getattr(stmt, 'module', '') or ''),
                bindings=[CppStructBinding(
                    name=b.name, target=b.target, nopass=b.nopass,
                    pass_arg=getattr(b, 'pass_arg', ''),
                    iface=getattr(b, 'iface', ''),
                    deferred=bool(getattr(b, 'deferred', False)),
                    non_overridable=bool(
                        getattr(b, 'non_overridable', False)),
                    generics=list(getattr(b, 'generics', []) or []),
                    # WHICH symbol the binding's target lives at.  F2018 C774
                    # allows a ``procedure`` binding to name either a module
                    # procedure of the DECLARING module or an external
                    # procedure with an explicit interface; only the first is
                    # the module's own symbol.  Asking the one owner lookup
                    # every call site uses (rather than assuming the struct's
                    # module) is what keeps a binding to an interface-block
                    # procedure at its bare ``F2C_ABI_PROC`` spelling.
                    target_module=(resolve_proc_init(b.target) or ''
                                   if resolve_proc_init is not None else ''))
                    for b in getattr(stmt, 'bindings', [])])
            result.append(cpp_struct)
            if into is not None:
                # Registered before the NEXT struct's members are mapped, so
                # a later type in this unit can fold its own constructor
                # default (see the docstring).
                into.setdefault(hu.file_id, []).append(cpp_struct)

        for child in getattr(hu, 'contains', []):
            result.extend(self._collect_hir_structs(child, flags,
                                                    abi_struct_names, ctx, into))
        self._unit_renames = _saved_renames
        return result

    @staticmethod
    def _one_def_per_name(defs: List[CppStructDef]) -> List[CppStructDef]:
        """The definitions this file's struct names denote, in a writable order.

        Only called for a file that DEFINES a name more than once — a
        derived type's scope is its scoping unit (F2018 19.1), so one file may
        contribute several distinct types spelled alike: a local ``TYPE(ci)``
        in each of four subroutines (``gap_dg_class_48``), an outer type
        re-declared inside a CONTAINS child (``gap_dg_alloc_comp_assign_4``),
        or a SEQUENCE type two units both declare (``gap_dg_import``).  C++
        has no such scope — the file's structs are emitted at global scope
        into one header — so the name is one entity there and the second
        definition of it does not compile (``redefinition of 'struct t'``).

        Two things are decided, and only the first is a choice:

        * WHICH definition the name denotes.  The name is the identity the
          whole program already uses — every consumer of this table folds it
          by name (``lower_to_cppir._build_struct_members``,
          ``_build_struct_proc_components``, ``hir.bindings``,
          ``struct_ctor.struct_type_map``), and so does every ``TYPE(x)``
          reference.  Those folds each keep the LAST definition the scan saw,
          so keeping the same one here is what makes the emitted body and
          every reference to that name one type.  Any other pick leaves the
          header emitting one type while the declarations mean another.
        * The ORDER they are written in.  A struct body names its members'
          types, so a definition must FOLLOW the definitions it names — the
          order the pass already produces for a file without collisions,
          because Fortran requires a type to be declared before it is used in
          its scoping unit.  A collision breaks that: ``gap_dg_finalize_44``
          declares ``foo`` in three modules and ``bar1``/``bar2``/``bar3``
          between them, each holding ``type(foo) :: b(2)`` by value, so a
          surviving ``foo`` left where its LAST declaration was written lands
          after them and the body is no longer a complete type where it is
          used.  The order is therefore computed as a dependency order over
          the survivors, depth-first from their first declarations, which for
          a file with no collision is exactly the source order.
        """
        last_def: Dict[str, CppStructDef] = {}
        for sd in defs:
            last_def[sd.name] = sd
        ordered: List[CppStructDef] = []
        placed: Set[str] = set()

        def _place(sd: CppStructDef, stack: Set[str]) -> None:
            if sd.name in placed or sd.name in stack:
                return
            stack.add(sd.name)
            named: Set[str] = set()
            for member in sd.members:
                collect_named_type_names(member.type, named)
            for dep in sorted(named):
                inner = last_def.get(dep)
                if inner is not None:
                    _place(inner, stack)
            stack.discard(sd.name)
            placed.add(sd.name)
            ordered.append(sd)

        for sd in last_def.values():
            _place(sd, set())
        return ordered

    @staticmethod
    def _resolve_struct_name_collisions(
            struct_defs: Dict[str, List[CppStructDef]]
            ) -> Dict[str, List[CppStructDef]]:
        """One definition per emitted struct name, per file.

        A file that defines a name once is passed through UNTOUCHED, so a
        program whose units do not reuse a derived-type name cannot be
        affected by this at all; the collision (see ``_one_def_per_name``) is
        settled here, once, rather than left for each reader to settle its own
        way.
        """
        resolved: Dict[str, List[CppStructDef]] = {}
        for file_id, defs in struct_defs.items():
            names = {sd.name for sd in defs}
            if len(names) == len(defs):
                resolved[file_id] = defs
                continue
            resolved[file_id] = TypeDeclPass._one_def_per_name(defs)
        return resolved

    @staticmethod
    def _in_scope_named_constants(ctx: Optional[PassContext],
                                  hu: Optional[HirUnit] = None
                                  ) -> List[Any]:
        """Every named constant in scope for *hu*, most-specific last.

        Two authorities, in the order a reference resolves through them:

        1. ``ctx.global_symbols`` — a module-scope PARAMETER is registered
           there, and the lookup works with no current unit set;
        2. the unit's OWN ``PARAMETER`` declarations, read from HIR.  A
           program-unit-local PARAMETER is NOT in the symbol table yet when
           this pass runs (TypeDeclPass is pass 14; ``param-collect`` is pass
           33), so ``real :: a(1:n)`` with a local ``n`` would otherwise keep
           its symbolic form — and a struct is emitted into a HEADER, where
           that name is not in scope, so the header cannot compile.  The
           traversal is ``src/hir/params.collect_unit_param_decls``, the same
           authority ``ExprTypeResolutionPass`` uses for unit PARAMETERs.

        The result is ``[(name_lower, HirSymbol), ...]`` and it is the ONE
        enumeration: the bound fold and the member-initializer fold both
        start here, so the two cannot disagree about which names the header's
        reader may assume.  Each is a list because two entries of one name can
        exist (a global and a unit-local) and the first match must win.
        """
        if ctx is None:
            return []
        pairs: List[Any] = []
        gs = getattr(ctx, 'global_symbols', None)
        if gs is not None:
            for key, sym in gs.items_global():
                if getattr(sym, 'is_parameter', False):
                    pairs.append((key, sym))
        if hu is not None:
            from src.hir.params import collect_unit_param_decls
            for _uname, bucket in collect_unit_param_decls([hu]).items():
                for name, decl in bucket.items():
                    for dsym in decl.variables:
                        if dsym.name.lower() == name:
                            pairs.append((name, dsym))
                            break
        return [(n, s) for (n, s) in pairs
                if getattr(s, 'init_value', None) is not None]

    def _member_init_param_values(self, ctx: Optional[PassContext],
                                  hu: Optional[HirUnit] = None,
                                  flags: Optional[TypeMappingFlags] = None
                                  ) -> Dict[str, str]:
        """``{name_lower: rendered C++ constant}`` for *hu*'s scope.

        The table a member's default initializer folds a named-constant
        reference through (``integer :: m = n``).  How a named constant
        RENDERS is not decided here — every entry is produced by the one
        authority ``src/param_expr.resolve_hir_param_expr``, exactly as
        ``ParamCollectPass`` renders the same declarations.  Only the SCOPE
        (which names are visible) comes from this pass, through
        ``_in_scope_named_constants``.

        Two iterations, because a constant's initializer may name another
        constant declared after it; an entry that still does not render after
        both is left out of the table, so a reference to it keeps the fold's
        loud "not a constant" answer instead of a guessed value.

        A PARAMETER ARRAY is skipped, exactly as
        ``param_expr.seed_param_values_from_imports`` skips one: this is a
        table of SCALAR constants, and recording an array constant under its
        bare name would answer every element or whole-array reference with
        the initializer of its FIRST element — a silently wrong value rather
        than an unresolved one.
        """
        pairs = [(n, s) for (n, s) in self._in_scope_named_constants(ctx, hu)
                 if not _is_array_symbol(s)]
        from src.param_expr import (resolve_hir_param_expr,
                                    seed_param_values_from_imports)
        table: Dict[str, str] = {}
        if hu is not None:
            # USE-imported module PARAMETERs first — the same seeding every
            # other constant consumer performs, so an initializer naming one
            # (``integer :: var_type = json_unknown``, where ``json_unknown``
            # is declared by a module this file does not convert) folds
            # exactly as it would in a PARAMETER declaration.
            seed_param_values_from_imports(
                table, getattr(ctx, 'external_module_use', None),
                hu.file_id, (hu.name or "").lower(), flags=flags)
        if not pairs:
            return table
        for _ in range(2):
            for name, sym in pairs:
                if name in table:
                    continue
                rendered = resolve_hir_param_expr(sym.init_value, table,
                                                  flags=flags)
                if rendered:
                    table[name] = rendered
        return table

    def _member_init_constant_inits(self, ctx: Optional[PassContext],
                                    hu: Optional[HirUnit] = None
                                    ) -> Dict[str, Any]:
        """``{name_lower: initializer HIR}`` for *hu*'s scope.

        The SAME enumeration as ``_member_init_param_values`` — one
        ``_in_scope_named_constants`` traversal, read as the constants'
        DECLARATIONS rather than as their rendered scalar text.  A named
        constant's value is its declaration (F2018 19.3.1), and the rendered
        table cannot express a value that is an aggregate, so an initializer
        that selects a COMPONENT of one (``integer :: m = p%c``) is reduced
        through these declarations by ``param_expr.inline_named_constants``.

        A named constant's value is its declaration whether that value is a
        scalar or an ARRAY.  ``inline_named_constants`` substitutes either,
        and the fold that consumes the result refuses a value it cannot
        state, so a component whose default IS a whole-array constant
        (``integer :: a(3) = z0``) is reduced to the constant's own
        initializer and folded as the element list the component needs,
        instead of being reported as unfoldable.  A member SELECTION on an
        aggregate constant stays the same node — it is not what this map
        answers, and it keeps its loud refusal.
        """
        return {name: sym.init_value
                for name, sym in self._in_scope_named_constants(ctx, hu)}

    @staticmethod
    def _fold_int(value: Any, gs: Any = None) -> Optional[int]:
        """Fold a PARAMETER's ``init_value`` to an int, or None.

        ``init_value`` is an HIR expression (usually ``HirLiteral``), not a
        Python scalar, so the constant-folding authority is consulted rather
        than poking at the node — the same path kind/length resolution uses.
        """
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        from src.hir.const_expr import eval_kind_constant
        got = eval_kind_constant(value, gs)
        return got if isinstance(got, int) and not isinstance(got, bool) \
            else None

    @staticmethod
    def _bound_resolver(ctx: Optional[PassContext],
                        hu: Optional[HirUnit] = None
                        ) -> Optional[Callable[[str], Optional[int]]]:
        """Fold a symbolic dimension bound to its integer value.

        Reads the named constants in scope for *hu* from the ONE enumeration
        (``_in_scope_named_constants`` — ``ctx.global_symbols`` first, then
        the unit's own HIR PARAMETER declarations), so a header's bound and a
        header's member default resolve the same name through the same scope.

        Only an INTEGER PARAMETER with a known numeric value folds — the
        restriction the rest of the pipeline applies to specification
        expressions (F2018 8.5.8.2).  Returns ``None`` for anything else so
        the mapper keeps its previous behaviour rather than inventing a value.
        """
        if ctx is None:
            return None
        pairs = TypeDeclPass._in_scope_named_constants(ctx, hu)
        if not pairs:
            return None
        gs = getattr(ctx, 'global_symbols', None)
        # First match wins: an entry that does not fold as an integer must not
        # stop a later one of the same name from being tried.
        by_name: Dict[str, List[Any]] = {}
        for name, sym in pairs:
            by_name.setdefault(name, []).append(getattr(sym, 'init_value', None))

        def resolve(name: str) -> Optional[int]:
            text = str(name).strip().lower()
            # ``tgc(1)`` — an element of a named-constant ARRAY is a constant
            # expression (F2018 19.3: the value of a named constant that is
            # an array is its array value), so the same table answers it.
            m = re.match(r'^([a-z_]\w*)\(\s*(\d+)\s*\)$', text)
            if m:
                index = int(m.group(2))
                for init in by_name.get(m.group(1), ()):
                    got = TypeDeclPass._fold_array_element(init, index, gs)
                    if got is not None:
                        return got
                return None
            for init in by_name.get(text, ()):
                got = TypeDeclPass._fold_int(init, gs)
                if got is not None:
                    return got
            return None

        return resolve

    @staticmethod
    def _fold_array_element(value: Any, index: int, gs: Any) -> Optional[int]:
        """Fold the 1-based *index*-th element of a named constant array."""
        from src.hir.nodes import HirArrayConstructor
        if not isinstance(value, HirArrayConstructor) or index < 1:
            return None
        elements = value.elements or []
        if index > len(elements):
            return None
        return TypeDeclPass._fold_int(elements[index - 1], gs)

    @staticmethod
    def _proc_init_resolver(ctx: Optional[PassContext],
                            hu: Optional[HirUnit] = None
                            ) -> Optional[Callable[[str], Optional[str]]]:
        """The module owning the procedure a component's default names.

        ``procedure(iface), pointer :: p => proc`` — the component defaults to
        ``proc`` in every object the type creates.  The C++ member is a
        ``void*`` code address (``procedure_designator_cpp_type``), so its
        default initializer must be that address, spelled at the symbol the
        CALL to ``proc`` would reach.  That question is
        ``hir.proc_owner.module_proc_owner``'s, and it reads the unit the type
        is declared in (``unit_name``) plus the module-use maps — so the ONE
        owner lookup every call site uses is consulted, rather than a second
        rule being invented here.  A name this unit's module does not define
        (a USE-imported procedure, e.g. json-fortran's ``string_to_real`` from
        ``json_string_utilities``) resolves through the flat
        ``module_proc_map``, exactly as a call to it would.

        Returns the owning module, ``""`` for a top-level procedure, or
        ``None`` when there is nothing to resolve — so the member keeps no
        initializer rather than one naming an arbitrary symbol.
        """
        if ctx is None or hu is None:
            return None
        from types import SimpleNamespace
        from src.hir.proc_owner import module_proc_owner
        # The view of the lowering context ``module_proc_owner`` reads: the
        # type's own unit supplies the unit identity (a MODULE, so its own
        # CONTAINS procedures resolve to it — branch 2a of that helper), and
        # the module-use maps come from the pass context.  A
        # ``SimpleNamespace`` because the fields are exactly these, and a
        # lowered unit's context carries dozens of unrelated ones.
        owner_ctx = SimpleNamespace(
            global_symbols=ctx.global_symbols,
            module_proc_map=ctx.module_proc_map or {},
            module_proc_members=ctx.module_proc_members or {},
            module_rename_map=ctx.module_rename_map or {},
            module_rename_owner=ctx.module_rename_owner or {},
            module_proc_imports=ctx.module_proc_imports or {},
            file_id=hu.file_id,
            unit_name=(hu.name or "").lower(),
            parent_unit_name="",
        )

        def resolve(name: str) -> Optional[str]:
            proc = str(name).strip().lower()
            if not proc:
                return None
            return module_proc_owner(proc, owner_ctx)

        return resolve

    def _module_var_struct_names(self, ctx: PassContext) -> Set[str]:
        """Struct names a module-level variable is typed by (cross-unit shared).

        Module variables are emitted as ``f2c::fortran_array`` descriptor
        mirrors whose element stride is the native compiler's span (see
        ModuleUsePass._record_module_var), so their element struct's layout
        must match the native ABI.  Reads the authority ``ctx.module_vars``
        (produced by ModuleUsePass) — no re-derivation from the HIR.
        """
        names: Set[str] = set()

        def _walk(t: CppType) -> None:
            if isinstance(t, CppNamedType):
                if t.name:
                    names.add(t.name.lower())
            elif isinstance(t, CppArrayType):
                _walk(t.element_type)

        for info_list in (ctx.module_vars or {}).values():
            for info in info_list:
                _walk(info.get("cpp_type"))
        return names

    def _struct_nested_closure(self, ctx: PassContext,
                               seed: Set[str]) -> Set[str]:
        """Close ``seed`` over nested derived-type members.

        A struct whose member is another derived type references that
        struct's definition, so if the outer struct mirrors the ABI its
        nested member structs must too (their offsets are read inside the
        outer layout).  Scans the same HIR units run() maps.
        """
        nested: Dict[str, List[str]] = {}
        for hu in ctx.hir_units:
            self._collect_struct_nesting(hu, nested)
        result = set(seed)
        changed = True
        while changed:
            changed = False
            for sname, deps in nested.items():
                if sname not in result:
                    continue
                for dep in deps:
                    if dep not in result:
                        result.add(dep)
                        changed = True
        return result

    def _collect_struct_nesting(self, hu: HirUnit,
                                nested: Dict[str, List[str]]) -> None:
        """Record ``{struct_name: [nested derived-type member names]}`` for a HIR unit."""
        from src.abi.mangle import derived_type_name
        for stmt in hu.body:
            if not isinstance(stmt, HirStructureDef):
                continue
            deps: List[str] = []
            for m in stmt.members:
                vt = (m.var_type or "").upper()
                if vt.startswith("TYPE(") and vt.endswith(")"):
                    # The C++ struct name, through the same ABI authority the
                    # definition used — a raw lowercase name would miss the
                    # adjacency for an escaped (libc-tag) type.
                    deps.append(derived_type_name(vt[5:-1].strip().lower()))
            nested.setdefault(stmt.name.lower(), []).extend(deps)
        for child in getattr(hu, 'contains', []):
            self._collect_struct_nesting(child, nested)

    def _collect_iface_return_types(self, hu: HirUnit) -> None:
        """Record ``proc name → result type`` for THIS unit's INTERFACE blocks.

        A USE-imported module interface is not visible here (the module's own
        unit was scanned separately, and the map is per-unit), so a
        ``PROCEDURE(mod_iface)`` naming one resolves to None rather than to
        some other unit's same-named interface.
        """
        for stmt in hu.body:
            if isinstance(stmt, HirInterfaceBlock):
                for proc, ft in (stmt.proc_return_types or {}).items():
                    self._iface_return_types[proc.lower()] = ft
        for child in getattr(hu, 'contains', []):
            self._collect_iface_return_types(child)

    @staticmethod
    def _iter_contains_units(hu: HirUnit) -> Iterator[HirUnit]:
        """Every CONTAINS descendant of *hu*, depth first."""
        for child in getattr(hu, 'contains', []) or []:
            yield child
            yield from TypeDeclPass._iter_contains_units(child)

    def _collect_hir_interfaces(self, hu: HirUnit,
                                result: Dict[str, List[str]],
                                bind_c_names: Dict[str, str],
                                bind_c_params: Dict[str, list],
                                bind_c_results: Dict[str, str],
                                flags: Optional[TypeMappingFlags] = None) -> None:
        """Scan a HIR unit for InterfaceBlock statements.

        A block whose source line this file's build does not compile declares
        nothing of the program being built: it is inside a conditional
        ``#ifdef`` branch the build's own macro state excludes, so its
        specifics are not in scope and its generic name is not the language's.
        Registering it anyway is what made the analysis resolve a name the
        build never had — ``json_string_utilities.F90``'s ``interface
        operator(//)`` sits under ``#ifdef USE_UCS4`` while 016's build carries
        only ``-DINT32 -DREAL64``, and the leaked binding turned every
        same-kind ``//`` in the module into a call of the specific
        ``ucs4_join_default``, i.e. a call of itself (unbounded recursion at
        run time).  The rule is the one the other per-name readers already
        apply (``module_use_pass``, ``symbol_collector``, ``kind_resolution``,
        ``generic_interface_resolve`` and this pass's own variable path): ask
        ``branch_scope.is_compiled`` before reading a declaration.  The
        emitted C++ still keeps every branch verbatim — the branch cut there
        belongs to the C++ compiler; only the ANALYSIS is told which one this
        build compiles.
        """
        from src.hir import branch_scope
        for stmt in hu.body:
            if not isinstance(stmt, HirInterfaceBlock):
                continue
            if not branch_scope.is_compiled(stmt):
                continue
            for proc, cname in (stmt.bind_c_names or {}).items():
                bind_c_names[proc] = cname
            for proc, params in (stmt.bind_c_params or {}).items():
                bind_c_params[proc] = params
            for proc, rtype in (stmt.bind_c_result or {}).items():
                bind_c_results[proc] = rtype
            # A BIND(C) interface function whose body declares NO result
            # variable states its C result type only in the HEAD's type
            # prefix (``integer function foo() bind(C, name="bar")``).
            # ``bind_c_result`` is filled from the body's declaration, so it
            # is empty here and the call site read the return type as
            # ``void`` — the call then became a void expression, and using it
            # in a comparison did not compile (measured:
            # gap_dg_binding_label_tests_23).  The head IS a declaration of
            # the result (F2018 R1528 prefix-spec), so it maps through the
            # same Fortran→C++ authority every other declared type does.
            if flags is not None:
                for proc, ftype in (getattr(stmt, 'proc_return_types', {})
                                    or {}).items():
                    if proc not in (stmt.bind_c_names or {}) \
                            or proc in bind_c_results or not ftype:
                        continue
                    _rty = self._decl_type_for_alias(ftype, flags)
                    if _rty is not None:
                        from src.abi.types import type_to_string as _tts
                        bind_c_results[proc] = _tts(_rty)
            if stmt.name and stmt.procedures:
                result[stmt.name] = stmt.procedures
            elif stmt.procedures:
                # Nameless interface (no generic name).  BIND(C) procedures
                # are the only ones lowered as bare C-symbol calls, so only
                # those register by procedure name — call sites / forward
                # declarations resolve them to the C ABI (MYSTRAN
                # UNIX_TIME.f03 declares INTERFACE FUNCTION C_TIME(TLOC)
                # BIND(C, NAME='time') ...).  Plain interface blocks
                # (explicit interfaces for external Fortran procedures)
                # stay out of interface_map: their call sites keep the
                # Fortran ABI (F2C_ABI_PROC + f2c_arg), matching how their
                # definitions are emitted.
                for p in stmt.procedures:
                    if p.lower() in (stmt.bind_c_names or {}):
                        result.setdefault(p, []).append(p)
        for child in getattr(hu, 'contains', []):
            self._collect_hir_interfaces(child, result, bind_c_names,
                                         bind_c_params, bind_c_results,
                                         flags)
