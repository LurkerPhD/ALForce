"""
Symbol collection pass.

Walks ``ctx.hir_units`` (typed HIR nodes) and populates the
global symbol table.  No longer reads the raw AST dict.
"""

from __future__ import annotations
from typing import AbstractSet, Any, Dict, List, Optional, Tuple, Set

from src.passes.infrastructure import Pass, PassContext, PassResult, flags_for_file
from src.diagnostics import DiagnosticCollector
from src.hir.nodes import (
    HirSymbol, HirDim, HirUseStmt,
    HirUnitKind, HirDeclaration, HirCrayPointerStmt, HirStmt, HirUnit,
)
from src.symbol_table import ScopedSymbolTable, unit_scope_key
from src.ast_nodes import FortranType

from src.cpp_ir.cpp_types import (
    CppFundamentalType, CppArrayType, CppStringType, CppNamedType, CppType,
)
from src.type_mapping import (
    fortran_to_cpp_type, TypeMappingFlags, int_type_name,
    cpp_name_to_fortran_base,
)
from src.cpp_ir.emitter import emit_abi_func_name
from src.hir.implicit import default_implicit_rules, collect_implicit_rules
from src.hir import branch_scope


def _cpp_type_name(tp: Optional[CppType]) -> str:
    """Get a string representation for any CppType."""
    if tp is None:
        return ""
    if isinstance(tp, CppFundamentalType):
        return tp.name
    if isinstance(tp, CppArrayType):
        base = _cpp_type_name(tp.element_type)
        if tp.extents:
            return f"{base}({'x'.join(tp.extents)})"
        return f"{base}(*)"
    if isinstance(tp, CppStringType):
        return f"character(len={tp.length})"
    return str(tp)


def _cpp_type_to_fort(tp: Optional[CppType]) -> str:
    """Best-effort Fortran type string from a CppType (for COMMON layout).

    The fundamental-name → Fortran base lookup is delegated to
    ``type_mapping.cpp_name_to_fortran_base`` — the single reverse
    authority.  An unknown name yields ``""`` so the caller's ``or`` chain
    keeps its own fallback (never a guessed type).
    """
    ct = tp
    if isinstance(ct, CppArrayType):
        ct = ct.element_type
    if isinstance(ct, CppStringType):
        return f"CHARACTER*{ct.length}" if ct.length > 1 else "CHARACTER"
    if isinstance(ct, CppFundamentalType) and ct.name:
        return cpp_name_to_fortran_base(ct.name) or ""
    return ""


class SymbolCollectorPass(Pass):
    """Collect all symbols from HIR units into a global symbol table.

    This pass:
    1. Walks all HIR units
    2. Extracts variable declarations (type, dimensions, COMMON, SAVE, etc.)
    3. Extracts subroutine/function signatures
    4. Populates ``ctx.global_symbols`` (unit-scoped) and ``ctx._cray_pointer_map``

    COMMON block layout (byte offsets / sizes) is the single responsibility
    of ``CommonLayoutPass`` — this pass only registers member symbols.

    Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
    """

    name = "symbol-collect"
    description = "Collect Fortran symbols into global symbol table"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"global_symbols", "_cray_pointer_map",
                          "iface_descriptor_dummies", "iface_return_types",
                          "iface_param_types", "defined_io_interface"}

    def __init__(self) -> None:
        # The table every helper below reads.  Declared, not initialised: it
        # is bound to ``ctx.global_symbols`` at the top of ``run()``, before
        # any helper runs — the pass has no working state outside a run, so a
        # ``None`` placeholder would only move the annotation away from the
        # type the code actually uses it as.
        self._symbols: ScopedSymbolTable
        self._dc = DiagnosticCollector()
        self._cray_pointer_map: Dict[tuple, str] = {}  # (unit, pointee) → pointer
        # The IMPLICIT rules of the unit currently being collected; bound by
        # _collect_implicit_rules() (called from _collect_from_hir_unit)
        # before any declaration or usage below reads it.
        self._implicit_rules: Dict[str, Tuple[str, int]]

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        # Program-unit scoped symbol table (scope 0 = global, one scope per
        # program unit).  Local variables go into their unit's scope so a
        # same-named variable in an unrelated unit cannot overwrite their
        # type/array-ness (flat-table pollution, see scope_nested).
        self._symbols = ctx.global_symbols
        self._cray_pointer_map = {}
        self._dc = DiagnosticCollector()
        # Per-unit scope keys for unnamed program units (a BLOCK DATA may be
        # nameless).  Collected in phase 1 and reused by phase 2's annotate so
        # both phases resolve the same scope for the same unit.
        self._scope_keys: Dict[int, str] = {}
        self._unnamed_unit_count = 0

        for hu in ctx.hir_units:
            file_flags = flags_for_file(ctx, hu.file_id)
            flags = TypeMappingFlags(
                int_width=file_flags.int_width,
                real_width=file_flags.real_width,
                name_suffix=ctx.name_suffix,
                compiler=file_flags.compiler,
            )
            self._collect_from_hir_unit(hu, flags)

        # ── Phase 2: annotate per-unit usage ──
        # Runs AFTER every unit's declarations and procedure names are
        # registered, so the flat-lookup guard in _annotate_unit_usage sees
        # cross-unit symbols (a later file's SUBROUTINE, a host variable, ...)
        # and never mints a bogus is_external scope symbol for them.
        def _use_imported_local_names(hu: HirUnit,
                                      inherited: Optional[Set[str]] = None) -> Set[str]:
            """Local names this unit imports via USE (host association included).

            A USE statement's ``rename_pairs`` are the authoritative list of
            names made available to the unit (``(local, original)``).  Names
            imported from a cross-file module are defined by that module and
            registered into the global scope by ModuleUsePass — which runs
            AFTER this pass — so ``_annotate_unit_usage`` must not mint a
            unit-scope symbol for a call-shaped reference to one (a module
            array element reference is modeled as HirFunctionCall when the
            array is declared in another file; the minted ``is_array=False``
            symbol would shadow the module array symbol in ABI classification,
            passing the descriptor address where the callee expects the data
            pointer).  An internal procedure sees its host's USE imports via
            host association, so ``inherited`` carries them down CONTAINS.

            Note: only the local names are extracted here (no module-variable
            resolution/visibility filtering — that is ModuleUsePass's
            ``_use_imported_names``, which needs the module declarations this
            pass does not resolve yet).
            """
            names = set(inherited or ())
            for s in hu.body:
                if isinstance(s, HirUseStmt):
                    for local, _orig in s.rename_pairs:
                        if local:
                            names.add(local.lower())
            return names

        def _annotate(hu: HirUnit, inherited: Optional[Set[str]] = None,
                      host_key: Optional[Tuple[str, str]] = None) -> None:
            # Pin the FILE as well as the name: the scope key is
            # (file_id, unit name), and without the id a same-named unit
            # resolves to the first one registered.  `_annotate_unit_usage`
            # WRITES to this scope (it mints an is_external symbol for an
            # implicit external call target), so annotating
            # xeigtsts_64_sources/schkee_64.F would otherwise declare into
            # the scope of TESTING/EIG/schkee.F — the defect class R76 fixed
            # for reads, here on the write side.  The host is pinned to the
            # same identity, for the same reason.
            self._symbols.set_current_unit(
                self._scope_name_for(hu), host_key=host_key,
                file_id=hu.file_id or "")
            imported = _use_imported_local_names(hu, inherited)
            self._annotate_unit_usage(hu, imported)
            for child in getattr(hu, 'contains', []):
                _annotate(child, imported, unit_scope_key(hu))
        for hu in ctx.hir_units:
            _annotate(hu)
        # Collection done — clear the current-unit pointer so cross-unit
        # passes read from the global scope (scope 0) until a per-unit
        # pass sets the current unit again.
        self._symbols.set_current_unit(None)

        # Write back to context
        ctx._cray_pointer_map = dict(self._cray_pointer_map)
        # The interface procedures' DUMMY declarations (position order), the
        # callee-side half of a ``PROCEDURE(iface) :: name`` call's argument
        # association.  Collected here, beside the symbols those dummies are
        # declared with — the traversal itself lives in ``hir.iface_dummies``
        # so every consumer reads one walk (AGENTS.md §8).
        from src.hir.iface_dummies import (interface_descriptor_dummies,
                                           interface_return_types,
                                           interface_param_types)
        ctx.iface_return_types = interface_return_types(
            getattr(ctx, 'hir_units', None) or [])
        ctx.iface_param_types = interface_param_types(
            getattr(ctx, 'hir_units', None) or [])
        ctx.iface_descriptor_dummies = interface_descriptor_dummies(
            ctx.hir_units)
        # Defined I/O also has a MODULE-LEVEL interface form
        # (``interface write(formatted) / module procedure s``), which no
        # type-bound table can answer.  Same one traversal every consumer
        # imports (``hir.iface_result_shape``).
        from src.hir.iface_result_shape import (
            defined_io_interface_specifics as _dio)
        ctx.defined_io_interface = _dio(ctx.hir_units)

        return PassResult.success(input_data, diagnostics=self._dc)

    # ── HIR-based unit collection ───────────────────────────

    def _register_dummy(self, name: str, is_optional: bool) -> None:
        """Register a unit's dummy in the current unit's scope.

        The dummy's role (``is_dummy``) and its OPTIONAL attribute
        (F2018 8.5.18) both come from the unit's own ``HirParam`` — the same
        authority the ABI signature is built from (``unit_hir``), so the
        signature's choice to skip the prologue dereference of an OPTIONAL
        dummy and the body's choice to inline that dereference at each use
        can never disagree about which dummies they are.

        Recording OPTIONAL here, as a symbol attribute, is what makes it
        answerable for a name resolved by host association: an internal
        (CONTAINS) subprogram that names its host's OPTIONAL dummy denotes
        the host's dummy (F2018 19.5.4), and the host's ``_p_<name>`` slot is
        what the child's reference must be lowered to
        (``lowering.expr_hir._is_optional_dummy``, which reads the host's own
        scope by KEY — ``host_chain`` / ``lookup_in_key``).
        gap_optional_host_dummy_in_contains: such a dummy has NO named object
        in the host body — every use of it is inlined as
        ``present_(_p_<name>)`` / ``*static_cast<T*>(_p_<name>)`` — so the
        child's bare reference named nothing at all.

        An existing symbol is left alone, exactly as before: two units of one
        file that carry the same name share one scope (``enter_scope``), and
        a later unit's declarations must not replace the earlier unit's
        symbol.
        """
        if self._symbols.lookup_current(name) is None:
            self._symbols.declare_current(name, HirSymbol(
                name=name, cpp_name=name, is_dummy=True,
                is_optional=is_optional))

    def _register_subroutine_symbols(self, hu: HirUnit, uname: str) -> None:
        """Register a SUBROUTINE unit name, its dummies and ENTRY points."""
        _glob = self._symbols.lookup_global(uname)
        if _glob is None:
            self._symbols.declare_global(uname, HirSymbol(
                name=uname, cpp_name=emit_abi_func_name(uname),
                is_procedure=True,
                is_elemental=hu.is_elemental,
            ))
        else:
            _glob.is_procedure = True
            # A COMMON member name that is also a procedure (e.g. FUNCTION
            # ISFT in isft.f vs COMMON /XSRTCM/ ... ISFT(4) in ifpmdc.f):
            # keep the COMMON membership (layout) but NOT the array-ness —
            # the procedure's call sites must not be re-classified as array
            # sections (NASTRAN xfadj1.f calls ISFT(...)).  Units that
            # declare the COMMON see the array via their own scope
            # (_register_common_current).
            if _glob.is_common:
                _glob.is_array = False
                _glob.dimensions = []
            if hu.is_elemental:
                _glob.is_elemental = True
        for p in hu.params:
            if p.name and not p.is_alternate_return:
                self._register_dummy(p.name.lower(), bool(p.is_optional))
        for entry in hu.entries:
            ename = entry.name.lower()
            if ename:
                self._symbols.declare_global(ename, HirSymbol(name=ename, cpp_name=emit_abi_func_name(ename), is_procedure=True))
            for ep in entry.params:
                if ep.name and not ep.is_alternate_return:
                    self._register_dummy(ep.name.lower(), bool(ep.is_optional))

    def _register_function_symbols(self, hu: HirUnit, uname: str) -> None:
        """Register a FUNCTION unit name, its dummies and ENTRY points."""
        ret_type_name = _cpp_type_name(hu.return_type) if hu.return_type else ""
        _glob = self._symbols.lookup_global(uname)
        if _glob is None:
            self._symbols.declare_global(uname, HirSymbol(
                name=uname, cpp_name=emit_abi_func_name(uname),
                fortran_type=ret_type_name,
                cpp_type=hu.return_type,
                is_procedure=True,
                is_elemental=hu.is_elemental,
            ))
        else:
            _glob.is_procedure = True
            # Same COMMON-member + procedure merge rule as the SUBROUTINE
            # branch: the procedure identity wins over a COMMON array member
            # of the same name (FUNCTION AI vs COMMON /BLK1/ AI(4) —
            # NASTRAN mis/ai.f / q4bmgd-family).
            if _glob.is_common:
                _glob.is_array = False
                _glob.dimensions = []
            if hu.is_elemental:
                _glob.is_elemental = True
        for p in hu.params:
            if p.name and not p.is_alternate_return:
                self._register_dummy(p.name.lower(), bool(p.is_optional))
        for entry in hu.entries:
            ename = entry.name.lower()
            if ename and self._symbols.lookup_global(ename) is None:
                self._symbols.declare_global(ename, HirSymbol(
                    name=ename, cpp_name=emit_abi_func_name(ename),
                    fortran_type=ret_type_name,
                    cpp_type=hu.return_type,
                    is_procedure=True,
                ))
            for ep in entry.params:
                if ep.name and not ep.is_alternate_return:
                    self._register_dummy(ep.name.lower(), bool(ep.is_optional))
        # The RESULT variable is the function's result entity — a name of
        # THIS unit, declared with the function's own result type (F2018
        # 15.6.2.4: with a RESULT clause the function name is NOT the result
        # variable and is not accessible in the body; the RESULT name is what
        # denotes the result).  It belongs in the symbol table for exactly the
        # reason the function NAME does one branch up — that name is the
        # result variable of a function WITHOUT a RESULT clause — and it must
        # carry ``cpp_type`` for the same reason: without it the name counts
        # as undeclared, so the implicit rule mints a f2c_r8 for it and a
        # component reference ``res%i`` then resolves against REAL (H008;
        # gfortran.dg/func_result_5.f90).  Only a DERIVED-TYPE result has
        # components, and such a result is always explicitly typed, so
        # ``hu.return_type`` is the answer whenever this is reached.
        if hu.result_name and hu.return_type is not None:
            rname = hu.result_name.lower()
            if self._symbols.lookup_current(rname) is None:
                self._symbols.declare_current(rname, HirSymbol(
                    name=rname, cpp_name=rname,
                    fortran_type=ret_type_name,
                    cpp_type=hu.return_type,
                ))

    def _register_unit_symbols(self, hu: HirUnit, uname: str) -> None:
        """Register the unit name, dummy params and ENTRY points as symbols."""
        if hu.kind == HirUnitKind.SUBROUTINE:
            self._register_subroutine_symbols(hu, uname)
        elif hu.kind == HirUnitKind.FUNCTION:
            self._register_function_symbols(hu, uname)
        if uname:
            # The unit's BIND(C) attribute belongs to its SYMBOL: it is what
            # decides the linker symbol the definition is emitted under, so
            # every reference must be able to ask for it without re-scanning
            # the unit (AGENTS.md §8 — name→attribute is the symbol table's
            # question).  Set on the GLOBAL entry the two registration
            # branches above created; a BIND(C) unit is never a dummy.
            _bsym = self._symbols.lookup_global(uname)
            if _bsym is not None and getattr(hu, 'is_bind_c', False):
                _bsym.is_bind_c = True
                _bsym.bind_c_name = getattr(hu, 'bind_c_name', '') or ''
            self._shadow_host_procedure_name(hu, uname)

    def _shadow_host_procedure_name(self, hu: HirUnit, uname: str) -> None:
        """Declare a CONTAINS child's OWN name in its own scope.

        A contained procedure's name is a local entity of that procedure
        (F2018 15.6.2.2), so it SHADOWS a same-named entity of the host: the
        module below declares an array ``S_REAL_SUM_2(10)`` and a contained
        function of the same name, and inside the function the name must
        denote the function.  Registered only in the GLOBAL scope (what the
        cross-unit call needs), host association found the host's array first
        — the reference was lowered as an array subscript on the host's
        storage (measured: ``rda += s_real_sum_2(f2c_arg(ido(...)))``, a
        float added to an array, gap_dg_host_assoc_function_7).

        A top-level unit needs no local entry: its name IS the global entity
        and nothing can shadow it.  An existing local symbol is left alone
        (a same-named CONTAINS child shares one scope).
        """
        if not self._symbols.host_chain(uname):
            return
        if self._symbols.lookup_current(uname) is not None:
            return
        glob = self._symbols.lookup_global(uname)
        local = HirSymbol(
            name=uname,
            cpp_name=(glob.cpp_name if glob is not None and glob.cpp_name
                      else emit_abi_func_name(uname)),
            fortran_type=(glob.fortran_type if glob is not None else ""),
            cpp_type=(glob.cpp_type if glob is not None else None),
            is_procedure=True,
            is_elemental=bool(getattr(glob, 'is_elemental', False)),
        )
        self._symbols.declare_current(uname, local)

    def _register_contained_procedure_names(self, hu: HirUnit) -> None:
        """Declare each CONTAINS child's name in the HOST's own scope.

        A contained procedure's name is an entity of the host's scoping unit
        (F2018 15.6.2.2) — the host's body calls it by name — and it
        SHADOWS a same-named entity the host can otherwise see.  The module
        below declares an array ``S_REAL_SUM_2(10)`` beside the contained
        function of that name, and the host's ``S_REAL_SUM_2(INT(RDA))``
        resolved to the array because only the GLOBAL symbol was visible
        (gap_dg_host_assoc_function_7).

        Runs AFTER ``_collect_declarations`` so it REPLACES a symbol the
        host's own declarations put there: the two spellings cannot denote
        different entities in one scoping unit, and the reference processor
        resolves the name to the internal procedure (measured against
        gfortran: that fixture's result is ``6*i``, the function's value).
        A same-named entry belonging to another host or another file lives in
        ITS scope and is untouched.
        """
        for child in getattr(hu, 'contains', []):
            cname = (child.name or "").lower()
            if not cname:
                continue
            self._symbols.declare_current(cname, HirSymbol(
                name=cname,
                cpp_name=emit_abi_func_name(cname),
                fortran_type=(_cpp_type_name(child.return_type)
                              if getattr(child, 'return_type', None) else ""),
                cpp_type=getattr(child, 'return_type', None),
                is_procedure=True,
                is_elemental=bool(getattr(child, 'is_elemental', False))))

    def _collect_implicit_rules(self, hu: HirUnit,
                                host_rules: Optional[Dict[str, Tuple[str, int]]] = None,
                                host_none: bool = False
                                ) -> None:
        """Collect this unit's IMPLICIT declaration rules (shared walk)."""
        # Shared single traversal in src/hir/implicit.py.  This consumer
        # keeps the DEFAULT rules even under IMPLICIT NONE: the rules here
        # are only a last-resort fallback for declared-but-untyped names.
        rules, _is_none = collect_implicit_rules(hu, host_rules, host_none)
        self._implicit_rules = rules or default_implicit_rules()

    def _pre_register_external_symbols(self, hu: HirUnit) -> None:
        """Pre-register EXTERNAL-declared names in the global scope."""
        # ── Pre-register EXTERNAL symbols (global scope — cross-unit) ──
        for stmt in hu.body:
            if isinstance(stmt, HirDeclaration) and stmt.var_type == "EXTERNAL":
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if vname and self._symbols.lookup_global(vname) is None:
                        self._symbols.declare_global(vname, HirSymbol(name=vname, cpp_name=vname))

    def _collect_external_flags(self, hu: HirUnit) -> None:
        """Propagate EXTERNAL onto the unit-scope symbols (per-unit declaration)."""
        # ── EXTERNAL is a per-unit declaration ──
        # An EXTERNAL dummy argument is a procedure (function pointer), not a
        # typed variable.  The unit-scope symbol (a dummy param or a type
        # declaration such as `integer fun`) shadows the global EXTERNAL symbol
        # in innermost-first lookups, so propagate the flag onto it — ABI
        # classification and param resolution then see the external nature
        # regardless of declaration order.
        for stmt in hu.body:
            if isinstance(stmt, HirDeclaration) and stmt.var_type == "EXTERNAL":
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if not vname:
                        continue
                    _local = self._symbols.lookup_current(vname)
                    if _local is not None:
                        _local.is_external = True

    def _implicit_base_of(self, name: str) -> str:
        """The IMPLICIT rule's base type name for *name* (F2018 7.8.2).

        Only the BASE — the width/kind follows from ``flags`` and is resolved
        by ``_implicit_cpp_type_of``.  ``""`` when the unit's rules give none
        (an IMPLICIT NONE unit, where the name really is undeclared).
        """
        if not name:
            return ""
        rule = self._implicit_rules.get(name[0].lower())
        if rule is None:
            return ""
        rule = rule if isinstance(rule, (tuple, list)) else (rule, 0)
        return str(rule[0] or "")

    def _implicit_cpp_type_of(self, name: str, hdims: List[HirDim],
                              flags: TypeMappingFlags) -> Optional[CppType]:
        """The C++ type the implicit rule gives an undeclared name.

        Delegates to ``type_mapping`` for the same reason
        ``_common_member_type`` does — the width, the kind default and the
        ``-i8``/``-r8`` flags are that layer's, and a second spelling of them
        here would drift.
        """
        base = self._implicit_base_of(name)
        if not base:
            return None
        _rule: Any = self._implicit_rules.get(name[0].lower())
        _pair = _rule if isinstance(_rule, (tuple, list)) else (_rule, 0)
        kind = _pair[1] if len(_pair) > 1 else 0
        try:
            return fortran_to_cpp_type(
                FortranType.from_decl(base, kind or 0, 0), flags)
        except Exception:
            return None

    def _collect_cray_pointers(self, hu: HirUnit, uname: str,
                               flags: TypeMappingFlags) -> None:
        """Register Cray pointer/pointee symbols from this unit's statements."""
        # ── Cray pointer statements ──
        for stmt in hu.body:
            if not isinstance(stmt, HirCrayPointerStmt):
                continue
            for pair in stmt.pairs:
                pname = pair.pointee_name.lower()
                ptr_name = pair.pointer_name.lower()
                dims_raw = pair.pointee_dims
                hdims = []
                if dims_raw:
                    for d in dims_raw:
                        if isinstance(d, list):
                            inner = d[0] if d else None
                            if isinstance(inner, int):
                                hdims.append(HirDim(lower=1, upper=inner))
                            elif isinstance(inner, str) and inner != "*":
                                hdims.append(HirDim(lower=None, upper=None, dim_expr=inner))
                            else:
                                hdims.append(HirDim(lower=None, upper=None))
                        elif isinstance(d, int):
                            hdims.append(HirDim(lower=1, upper=d))
                if ptr_name:
                    if ptr_name not in self._symbols:
                        self._symbols[ptr_name] = HirSymbol(
                            name=ptr_name, cpp_name=ptr_name,
                            cpp_type=CppFundamentalType(int_type_name(8), 8),
                        )
                    elif ptr_name in self._symbols:
                        self._symbols[ptr_name].cpp_type = CppFundamentalType(int_type_name(8), 8)
                if pname and ptr_name:
                    # Key by (unit, pointee): the same pointee name can exist in
                    # several program units (e.g. `a` in different subroutines),
                    # and each scope's symbol must be annotated independently.
                    self._cray_pointer_map[(uname, pname)] = ptr_name
                if pname and pname not in self._symbols:
                    # The POINTER statement's own parenthesised dims are the
                    # authority for whether the pointee is an ARRAY.  A pointee
                    # written without them — ``pointer (p, x)`` — designates a
                    # SCALAR view, or a PROCEDURE when its declaration says so
                    # (``integer, external :: fnpte``).  Marking it an array
                    # regardless made every bare pointee ``is_array`` with no
                    # extents, and a call through one then lowered as a
                    # SUBSCRIPT of a declared scalar: ``fnpte(7)`` emitted
                    # ``f2c_i4 fnpte = {0}; tmp = fnpte(7);`` — "'fnpte' cannot
                    # be used as a function" (gap_dg_cray_pointers_7).
                    #
                    # The TYPE comes from the IMPLICIT rule when no declaration
                    # states one, exactly as it does for any other undeclared
                    # name: ``pointer (parr2, arr2(3))`` with no ``real arr2``
                    # in sight is REAL because ``a`` implies REAL (F2018 7.8.2).
                    # Left untyped the pointee had ``cpp_type = None``, so
                    # ``DeclResolutionPass`` never wrapped it as the array view
                    # the ``set_ptr`` fixup binds — the declaration vanished and
                    # the body subscripted a name nothing declared
                    # (measured: cray_pointer_basic's ``arr2``).
                    self._symbols[pname] = HirSymbol(
                        name=pname, cpp_name=pname,
                        is_array=bool(hdims), dimensions=hdims,
                        fortran_type=self._implicit_base_of(pname),
                        cpp_type=self._implicit_cpp_type_of(pname, hdims, flags),
                    )
                elif pname:
                    sym = self._symbols[pname]
                    # A POINTEE is DATA.  ``pointer (p, x)`` with no type
                    # declaration for ``x`` leaves it to the implicit rule, and
                    # by the time this collector runs the DECLARATION walk has
                    # already read the uses — ``write(6,*) x(1)`` makes ``x``
                    # look like a function reference, so the symbol carries
                    # ``is_procedure`` / ``used_as_function`` and the header
                    # declared a PROCEDURE ``F2C_ABI_PROC(x)(void*)`` while the
                    # body subscripted it (measured: cray_pointer_basic's
                    # ``pointer (parr2, arr2(3))`` → "'arr2' was not declared
                    # in this scope").  Being the pointee of a Cray POINTER
                    # statement IS the declaration that it denotes storage:
                    # the statement names a variable, not a procedure.
                    sym.is_procedure = False
                    sym.used_as_function = False
                    # Same rule on the already-declared path: the statement's
                    # dims decide, and with none the DECLARATION's own answer
                    # stands (``pointer (p, a)`` + ``real a(10)`` is an array
                    # because the declaration says so, not because it is a
                    # pointee).
                    if hdims:
                        sym.is_array = True
                        sym.dimensions = hdims
                    elem_type = sym.cpp_type
                    if elem_type and not isinstance(elem_type, CppArrayType) and hdims:
                        # An extent is the DECLARED upper bound when the
                        # statement states one as a constant, and the SYMBOL
                        # it names otherwise — ``pointer (ip, pte(o,m,n))``
                        # with ``integer, parameter :: o = 4`` is a rank-3
                        # pointee whose extents ARE ``o``, ``m`` and ``n``.
                        # Writing "0" for a symbolic bound left the pointee a
                        # rank-3 array of extent (0,0,0), so every subscript
                        # folded to offset 0 and the aliasing looked broken
                        # (measured: gap_dg_cray_pointers_2's ``ptr2`` recomputes
                        # the same index for every element; gfortran answers 0
                        # mismatches, we answered 20 on the minimal shape).
                        # ``"0"`` stays for the bound that really is
                        # unrepresentable (an assumed-size ``*``).
                        def _extent_text(d: Any) -> str:
                            if d.upper is not None:
                                return str(d.upper)
                            if getattr(d, 'dim_expr', ''):
                                return str(d.dim_expr)
                            if d.lower is not None:
                                return str(d.lower)
                            return "0"
                        extents = [_extent_text(d) for d in hdims]
                        sym.cpp_type = CppArrayType(element_type=elem_type, extents=extents)

    def _scope_name_for(self, hu: HirUnit) -> str:
        """The symbol-scope key for one HIR program unit.

        Named units scope under their lowercased name.  An unnamed unit — in
        practice only BLOCK DATA, which Fortran allows to be nameless (a
        nameless main program is normalized to ``implied_program`` by the
        parser) — scopes under a synthetic key so its declarations land in
        its OWN scope.  Without a scope a nameless BLOCK DATA unit would
        collect its type declarations into whatever scope the previous unit
        left current (or the global scope when it is the first unit), and the
        COMMON branch would then clobber the authoritative merged member type
        (e.g. ``INTEGER*8 I8`` → ``f2c_i8``) with the implicit type — the
        exact failure per-unit scopes exist to prevent, unreachable by a unit
        with no name.  The synthetic key starts with ``_`` (not a legal
        Fortran identifier start), so it cannot collide with a real unit
        name; the leading underscore also distinguishes it from
        ``implied_program``.
        """
        if hu.name:
            return hu.name.lower()
        key = self._scope_keys.get(id(hu))
        if key is None:
            self._unnamed_unit_count += 1
            key = f"_f2c_unnamed_unit_{self._unnamed_unit_count}"
            self._scope_keys[id(hu)] = key
        return key

    def _collect_from_hir_unit(self, hu: HirUnit, flags: TypeMappingFlags,
                               host_rules: Optional[Dict[str, Tuple[str, int]]] = None,
                               host_implicit_none: bool = False) -> None:
        """Collect symbols from a single HIR unit.

        ``host_rules`` / ``host_implicit_none`` are the enclosing unit's
        IMPLICIT answer, for a CONTAINS child — implicit typing is HOST
        ASSOCIATED (F2018 19.3.1), so a module's
        ``IMPLICIT CHARACTER(LEN=*)(Q)`` types its contained procedures'
        undeclared dummies too.
        """
        uname = hu.name.lower() if hu.name else ""

        # ── Program-unit scope ──
        # Local declarations below go into this unit's scope so an unrelated
        # unit's same-named variable cannot overwrite their type/array-ness
        # (flat-table pollution, see scope_nested).  Subroutine/function/
        # ENTRY names, COMMON members and EXTERNAL names are cross-unit and
        # live in the global scope (scope 0).  BLOCK DATA is a program unit
        # too: its type declarations (e.g. ``CHARACTER UFM*23`` before
        # ``COMMON /XMSSG/ UFM``) must land in its OWN scope, not the global
        # one — otherwise the COMMON branch clobbers the authoritative
        # merged member type with the implicit type.  This applies to
        # NAMELESS BLOCK DATA as well, which enters a synthetic scope
        # (``_scope_name_for``): the ``uname and`` guard below would otherwise
        # skip it, dropping its declarations into the previous unit's scope
        # (position-dependent pollution) or the global scope.
        if hu.kind in (HirUnitKind.SUBROUTINE, HirUnitKind.FUNCTION,
                       HirUnitKind.PROGRAM, HirUnitKind.MODULE,
                       HirUnitKind.SUBMODULE,
                       HirUnitKind.BLOCK_DATA):
            # The scope is keyed by (file_id, unit name): same-named units in
            # DIFFERENT files must not share a declaration table (14
            # SUBROUTINE XERBLA, four PROGRAM DMD_TEST — see
            # ScopedSymbolTable._unit_scope).
            self._symbols.enter_scope(self._scope_name_for(hu),
                                      file_id=hu.file_id or "")

        # ── Register unit symbols ──
        self._register_unit_symbols(hu, uname)

        # ── Collect IMPLICIT rules (host associated for a CONTAINS child) ──
        self._collect_implicit_rules(hu, host_rules, host_implicit_none)

        # ── Pre-register EXTERNAL symbols (global scope — cross-unit) ──
        self._pre_register_external_symbols(hu)

        # ── Process body declarations ──
        # BLOCK ... END BLOCK (F2008 8.1.4) is the one Fortran construct
        # whose local declarations land inside an executable construct body
        # (the AST→HIR bridge flattens the block into the enclosing body),
        # so declaration collection walks nested construct bodies too —
        # otherwise H007 reports BLOCK locals as unresolved from any
        # nesting position (MYSTRAN LK1/L1A/LOADC.f03: HAS_STATIC_LOAD /
        # STATSUB_REQ / RESOLVED_IDX / K).
        # The set of dummy-argument names, read (never written) by the
        # declaration walk below and by _collect_external_decl.
        dummy_names: Set[str] = {hp.name.lower() for hp in hu.params
                                 if hp.name and not hp.is_alternate_return}
        iface_names = self._interface_body_names(hu.body)
        self._collect_declarations(hu.body, flags, dummy_names, iface_names)
        # ── An interface BODY declares its name in this unit ──
        #
        # F2018 15.4.3.2: "An interface body ... specifies the EXTERNAL
        # attribute and an explicit specific interface for an external
        # procedure or a dummy procedure.  IF THE NAME OF THE DECLARED
        # PROCEDURE IS THAT OF A DUMMY ARGUMENT IN THE SUBPROGRAM CONTAINING
        # THE INTERFACE BODY, THE PROCEDURE IS A DUMMY PROCEDURE; otherwise,
        # it is an external procedure."
        #
        # The set above was collected for one purpose — combining it with a
        # POINTER attribute to recognize a PROCEDURE POINTER — and the two
        # name classifications the same sentence states were never made.  A
        # dummy whose name a body declares therefore had NO symbol claiming
        # it: the implicit-typing fallback typed it by its first letter, and
        # the ABI slot became an ordinary value.  Measured: gap_dg_mapping_1's
        # ``interface yoagly / pure function ugly(n) ...`` inside
        # ``function tricky(str,ugly)``, whose ``ugly`` came out
        # ``f2c_r4`` and was then CALLED as a function pointer — SIGSEGV.
        #
        # Both facts are the unit's own (its dummy list, its interface
        # bodies), so no sidecar is involved: the same two inputs decide both
        # classifications, exactly as the standard's sentence does.
        #
        # Only the DUMMY-PROCEDURE half is recorded here.  The other half of
        # the same sentence (``otherwise, it is an external procedure``) adds
        # nothing this collector can state correctly: an interface body's
        # name may be a MODULE procedure of this module (``module procedure``
        # in the generic, or a body for a function the module also defines),
        # and marking it ``is_external`` would type it as an opaque code
        # address instead of the procedure it is — the symbol a direct call
        # resolves through must keep whatever the declaration layer gave it.
        # A name that really is an external procedure already gets that fact
        # from the call sites that reference it (``used_as_function``),
        # which is the per-unit answer the ABI reads.
        for _nm in sorted(iface_names & dummy_names):
            self._add_or_update_symbol(_nm, used_as_function=True,
                                       is_dummy=True)

        # ── EXTERNAL is a per-unit declaration ──
        self._collect_external_flags(hu)

        # ── Cray pointer statements ──
        self._collect_cray_pointers(hu, uname, flags)

        # ── Annotate usage of this unit's scope symbols ──
        # (Moved to a post-collection phase in run(); see _annotate_unit_usage.)

        # ── Recurse into CONTAINS ──
        # Record the host-association parent BEFORE descending: the child's
        # scope is entered inside _collect_from_hir_unit, and lookup() later
        # follows child → host to resolve the host unit's locals (Fortran
        # host association — e.g. an INTENT(IN) dummy forwarded from the
        # internal subprogram keeps its const-ness, gap_intent_in_forward_contains).
        # Both ends are recorded as scope KEYS: one file may contain the same
        # child name under several hosts (json_value_module.F90's five
        # json_add_*_by_path each contain a ``create``), and a name-keyed
        # record would give them all one host
        # (gap_same_named_contains_host_member_type).
        self._register_contained_procedure_names(hu)
        for child in getattr(hu, 'contains', []):
            _cname = child.name.lower() if child.name else ""
            if uname and _cname:
                self._symbols.set_host(unit_scope_key(child),
                                       unit_scope_key(hu), host_kind=hu.kind)
            # ``host_implicit_none=False`` on purpose: this consumer keeps
            # the DEFAULT rules as its fallback even under IMPLICIT NONE
            # (see ``_collect_implicit_rules``), so only the host's rule
            # TABLE is inherited here.
            self._collect_from_hir_unit(child, flags,
                                        host_rules=self._implicit_rules,
                                        host_implicit_none=False)
    def _annotate_unit_usage(self, hu: HirUnit,
                             use_imported: Optional[Set[str]] = None) -> None:
        """Mark scope symbols with how this unit uses each name.

        ``used_as_function``: the name is called as a function/subroutine in
        this unit.  A name with no unit-scope symbol (implicit external call,
        e.g. ``X = EXT(...)`` without a declaration or EXTERNAL) gets an
        ``is_external`` scope symbol so it is recognized as a procedure.
        ``used_as_variable``: the name is referenced as a variable in this
        unit (assignment target, array ref, I/O item, ...).

        *use_imported* are the local names this unit imports via USE (see
        ``_use_imported_local_names`` in run()) — they are defined by their
        module and must never be minted.
        """
        from src.passes.hir_utils import collect_func_calls, collect_hir_var_names
        from src.abi.mangle import safe_ident as _safe_ident

        imported = set(use_imported or ())
        call_names: Set[str] = set()
        for s in hu.body:
            # Pass the scoped table so array-element references modeled as
            # HirFunctionCall (Fortran ``name(expr)`` ambiguity) are not
            # collected as procedure calls.  Module variables are not yet in
            # the global scope at this pass (ModuleUsePass runs after), so a
            # USE-imported array still lands here — ModuleUsePass installs
            # the real symbol into the using unit's scope afterwards.
            collect_func_calls(s, call_names, gs=self._symbols)
        for cname in sorted(call_names):
            sym = self._symbols.lookup_current(cname)
            # A CRAY POINTEE is DATA even when a use looks like a call: the
            # ``name(expr)`` in ``write(6,*) x(1)`` is a SUBSCRIPT, and
            # ``collect_func_calls`` cannot tell that from a reference to a
            # procedure because the symbol's array-ness is only established by
            # the POINTER statement itself (collected in
            # ``_collect_cray_pointers``, also by this pass).  Marking it a
            # function made the header declare ``F2C_ABI_PROC(x)(void*)`` and
            # the body subscript it — "'arr2' was not declared in this scope"
            # (measured: cray_pointer_basic's ``pointer (parr2, arr2(3))``).
            #
            # The test is the POINTER statement's own record — the per-unit,
            # per-pointee map this pass already built — because
            # ``cray_pointer_name`` is written by a LATER pass
            # (``CrayPointerResolverPass``) and is still empty here.
            if self._cray_pointer_map.get((hu.name.lower(), cname)):
                continue
            if sym is None:
                # Do NOT mint an is_external scope symbol for a name that is
                # already defined anywhere (host variable, global procedure,
                # COMMON member, ...) — e.g. a CONTAINS subprogram calling a
                # host array element ``a(1)`` which the HIR models as a call.
                # Such a scope symbol would shadow the real definition in
                # ``gs.get()`` flat fallback and break array lowering.
                if self._symbols.get(cname) is not None:
                    continue
                # A USE-imported name is defined by its module (declared in
                # another unit; ModuleUsePass registers it in the global scope
                # right after this pass).  Minting a local shadow here would
                # hide the module array symbol from call-ABI classification,
                # passing the descriptor address where the callee expects the
                # data pointer (gap_module_array_explicit_shape).
                if cname in imported:
                    continue
                # Implicit external call target: keep is_external=False —
                # is_external is reserved for explicit EXTERNAL declarations
                # (global scope).  A plain ABI call (F2C_ABI_PROC) with a
                # forward declaration handles it.
                sym = HirSymbol(name=cname, cpp_name=_safe_ident(cname))
                self._symbols.declare_current(cname, sym)
            sym.used_as_function = True

        for vname in sorted(collect_hir_var_names(hu.body, gs=self._symbols)):
            sym = self._symbols.lookup_current(vname)
            if sym is not None:
                sym.used_as_variable = True

    def _collect_common_members(self, stmt: HirDeclaration,
                                stored_common_name: str,
                                flags: TypeMappingFlags) -> None:
        """Register COMMON block members in global + unit scopes."""
        for sym in stmt.variables:
            vname = sym.name.lower()
            if not vname:
                continue
            self._collect_common_member(
                sym, vname, stored_common_name, stmt, flags)

    def _collect_common_member(self, sym: HirSymbol, vname: str,
                               stored_common_name: str, stmt: HirDeclaration,
                               flags: TypeMappingFlags) -> None:
        """Register one COMMON member in global + unit scopes."""
        hdims = sym.dimensions if sym.is_array else []
        # Resolve type from the explicit declaration or implicit rules.
        # Meta COMMON declarations carry fortran_type="" (ast_to_hir); a real
        # type string is present only when the member is explicitly typed.
        ft_sym = (sym.fortran_type or "").upper()
        cpp_type, imp_type = self._common_member_type(
            vname, ft_sym, stmt, flags)
        cur = self._symbols.lookup_current(vname)
        # A unit-scope explicit type declaration (e.g. `character*8 cc`
        # before `common /g/ cc`) is authoritative for the member type.
        _eff_cpp = cpp_type
        _eff_ft = ft_sym or imp_type
        if cur is not None and cur.cpp_type is not None:
            _eff_cpp = cur.cpp_type
            _eff_ft = _cpp_type_to_fort(cur.cpp_type) or _eff_ft
        if cur is not None and cur.fortran_type:
            _eff_ft = cur.fortran_type
        self._register_common_global(
            vname, hdims, _eff_cpp, _eff_ft, stored_common_name)
        self._register_common_current(
            vname, hdims, _eff_cpp, _eff_ft, stored_common_name)

    def _common_member_type(self, vname: str, ft_sym: str, stmt: HirDeclaration,
                            flags: TypeMappingFlags) -> Tuple[Optional[CppType], str]:
        """Resolve a COMMON member's (cpp_type, imp_type) from decl/implicit."""
        cpp_type = None
        imp_type = ""
        if ft_sym and ft_sym not in ("", "INTEGER", "REAL"):
            cpp_type = fortran_to_cpp_type(
                FortranType.from_decl(ft_sym, stmt.kind, stmt.length), flags)
        if cpp_type is None:
            _rule_t = self._implicit_rules.get(vname[0], ("REAL", 0))
            _rule_t = _rule_t if isinstance(_rule_t, (tuple, list)) \
                else (_rule_t, 0)
            imp_type = _rule_t[0]
            imp_kind = _rule_t[1] if len(_rule_t) > 1 else 0
            # Single source of truth: delegate every implicit base to
            # type_mapping — never hardcode f2c_* names or a fixed width.
            # An explicit kind (IMPLICIT REAL*8) is threaded so the member is
            # not silently demoted (audit round 9 F2).
            cpp_type = fortran_to_cpp_type(
                FortranType.from_decl(imp_type, imp_kind or 0, 0), flags)
        return cpp_type, imp_type

    def _register_common_global(self, vname: str, hdims: List[HirDim],
                                eff_cpp: Optional[CppType], eff_ft: str,
                                stored_common_name: str) -> None:
        """Register the merged-layout (global-scope) COMMON symbol.

        When the name is ALSO a global procedure (e.g. ``FUNCTION AI`` in one
        file and ``COMMON /BLK1/ ... AI(4)`` in another — NASTRAN mis/ai.f +
        q4bmgd-family), the COMMON registration must NOT overwrite the
        procedure's array-ness / type: strir1.f calls ``AI(...)`` as a
        function, and a COMMON-array overwrite would re-classify the call as
        an array section (vector_subscript).  Units that actually declare the
        COMMON see the correct array via their OWN scope
        (``_register_common_current``); the global symbol keeps the procedure
        identity and only records the COMMON membership.
        """
        gexist = self._symbols.lookup_global(vname)
        if gexist is None:
            gexist = HirSymbol(
                name=vname, cpp_name=vname, fortran_type=eff_ft,
                cpp_type=eff_cpp, storage_class="COMMON",
                common_name=stored_common_name, is_common=True,
                is_array=len(hdims) > 0, dimensions=hdims)
            self._symbols.declare_global(vname, gexist)
        else:
            gexist.storage_class = "COMMON"
            gexist.common_name = stored_common_name
            gexist.is_common = True
            if gexist.cpp_type is None and not gexist.is_procedure:
                gexist.cpp_type = eff_cpp
            if hdims and not gexist.dimensions and not gexist.is_procedure:
                gexist.is_array = True
                gexist.dimensions = hdims

    def _register_common_current(self, vname: str, hdims: List[HirDim],
                                 eff_cpp: Optional[CppType], eff_ft: str,
                                 stored_common_name: str) -> None:
        """Register the unit-scope COMMON symbol (per-unit dims/types)."""
        cur = self._symbols.lookup_current(vname)
        if cur is None:
            cur = HirSymbol(
                name=vname, cpp_name=vname, fortran_type=eff_ft,
                cpp_type=eff_cpp, storage_class="COMMON",
                common_name=stored_common_name, is_common=True,
                is_array=len(hdims) > 0, dimensions=hdims)
            self._symbols.declare_current(vname, cur)
        else:
            cur.is_common = True
            cur.common_name = stored_common_name
            if cur.cpp_type is None:
                cur.cpp_type = eff_cpp
            if hdims:
                cur.is_array = True
                cur.dimensions = hdims

    # ── Recursive declaration collection ────────────────────────

    def _collect_declarations(self, body: List[HirStmt], flags: TypeMappingFlags,
                              dummy_names: Set[str],
                              iface_names: AbstractSet[str] = frozenset()
                              ) -> None:
        """Collect HirDeclarations from *body* and every nested construct body.

        BLOCK constructs (F2008 8.1.4) are the only Fortran construct that
        declares locals inside an executable body; the AST→HIR bridge
        flattens them into the enclosing body, so the scoped symbol table
        must walk construct bodies to see block locals.
        """
        from src.passes.hir_utils import CONSTRUCT_BODY_ATTRS
        for stmt in body:
            self._collect_hir_declaration(stmt, flags, dummy_names=dummy_names,
                                          iface_names=iface_names)
            for attr in CONSTRUCT_BODY_ATTRS:
                block = getattr(stmt, attr, None)
                if isinstance(block, list):
                    self._collect_declarations(block, flags, dummy_names,
                                               iface_names)

    @staticmethod
    def _interface_body_names(body: List[HirStmt]) -> Set[str]:
        """Procedures this unit's INTERFACE blocks declare by an interface BODY.

        ``INTERFACE / SUBROUTINE sp(a,b) ... / END INTERFACE`` names an
        external procedure and states its interface; nothing else in the unit
        declares it.  Combined with a ``POINTER`` attribute on the same name
        it is what makes that name a PROCEDURE POINTER (F2018 8.5.16: the
        POINTER statement's interface is the one the interface body states),
        which is the fact the ABI needs — a code address, not a value.
        """
        from src.hir.nodes import HirInterfaceBlock
        names: Set[str] = set()
        for stmt in body:
            if isinstance(stmt, HirInterfaceBlock):
                names.update((p or "").lower() for p in stmt.procedures)
        return names

    def _collect_hir_declaration(self, stmt: HirStmt, flags: TypeMappingFlags,
                                 dummy_names: AbstractSet[str] = frozenset(),
                                 iface_names: AbstractSet[str] = frozenset()
                                 ) -> None:
        """Extract symbols from a HIR Declaration statement.

        *dummy_names* is read-only here — it is only ever tested for
        membership (``vname in dummy_names``, see ``_collect_external_decl``)
        — so it is an ``AbstractSet``, not a ``Set``: the read-only view the
        body actually uses, and the type a frozen default fits.  The
        ``frozenset`` default is safe precisely because nothing mutates it.
        """
        if not isinstance(stmt, HirDeclaration):
            return
        # A declaration in a conditional branch THIS FILE'S BUILD does not
        # compile declares nothing of the program being built, so it must not
        # enter the symbol table — which is the single authority for "what
        # does this name denote".  ``json_kinds`` declares ``IK`` in every
        # branch of its chain: registering the first (``int8``, 1 byte) made
        # every reader of ``IK`` see 1 byte where the build's own branch
        # (``#else`` → ``int32``) has 4, and a generic specific's dummy came
        # out ``f2c_i1`` against a 4-byte actual (H008).  See
        # src/hir/branch_scope.py.
        if not branch_scope.is_compiled(stmt):
            return
        var_type = stmt.var_type

        if var_type == "PARAMETER":
            # A PARAMETER statement DECLARES its entities (F2018 R833/R834):
            # it names them a named constant, and an entity with no other
            # type declaration takes the unit's IMPLICIT rule (7.4.4.2).  A
            # separate pass renders the VALUE, but the SYMBOL is this pass's
            # job — leaving it unregistered meant a module constant declared
            # only this way never entered the module's export set (and a
            # using unit silently minted an implicit local of the same name,
            # or failed H007 under IMPLICIT NONE).  ``_collect_regular_decl``
            # keeps an already-declared entity's type and records the value,
            # so the two spellings (typed declaration + PARAMETER statement,
            # and PARAMETER statement alone) land in one place.
            for sym in stmt.variables:
                self._collect_regular_decl(
                    sym, flags, stmt.kind, stmt.length,
                    list(stmt.attributes or []) + ["PARAMETER"])
            return

        if var_type == "COMMON":
            self._collect_common_members(
                stmt, stmt.common_name or "_BLANK_", flags)
            return

        if var_type == "EXTERNAL":
            self._collect_external_decl(stmt, dummy_names)
            return

        if var_type == "INTRINSIC":
            # F2018 10.1.6.3: the named procedures are INTRINSIC in THIS
            # scoping unit, so a generic interface of the same spelling does
            # not apply to a reference here (10.1.6.2 p3).  Registered in the
            # declaring unit's scope — never globally: another unit may
            # declare the same spelling as an external procedure.
            for sym in stmt.variables:
                vname = sym.name.lower()
                if vname:
                    self._add_or_update_symbol(vname, is_intrinsic_name=True)
            return

        if var_type == "PROCEDURE":
            # ``PROCEDURE(iface) :: name`` — register the name ONLY.  Its
            # result type comes from the named abstract interface, which
            # TypeDeclPass resolves at unit granularity; assigning a type
            # here would run the IMPLICIT fallback first and hand a LOGICAL
            # dummy an implicit-REAL type off the letter of its name
            # (``select`` → S → REAL), which is the very bug that made a
            # LOGICAL result be read out of XMM0 (sgees.f:412).
            #
            # The interface NAME is recorded, though: it is the declared fact
            # that keys the interface's dummy declarations, and a call
            # THROUGH this dummy reads what its dummies declare from them
            # (``hir.iface_dummies``).  Stated once here, in the declaration's
            # own attribute list.
            iface_name = ""
            for attr in (stmt.attributes or []):
                _a = str(attr).strip()
                if _a.upper().startswith("PROCEDURE(") and _a.endswith(")"):
                    iface_name = _a[len("PROCEDURE("):-1].strip().lower()
                    break
            # F2018 R1512 gives the declaration two forms, and only ONE
            # declares a procedure POINTER: with the ``POINTER`` attribute
            # the entities hold a code address of their own; without it they
            # are external procedures whose interface is being stated.  The
            # attribute is the declaration's own word for which one it is —
            # reading every PROCEDURE declaration as a pointer made
            # ``procedure(ai) :: f`` (an external function's interface)
            # lower its call as a call THROUGH a variable no declaration
            # creates (measured: gap_dg_proc_decl_15's bare ``f``).
            is_ptr = any(str(a).strip().upper() == "POINTER"
                         for a in (stmt.attributes or []))
            for sym in stmt.variables:
                vname = sym.name.lower()
                if vname:
                    self._add_or_update_symbol(
                        vname, is_dummy=vname in dummy_names,
                        used_as_function=True, is_proc_pointer=is_ptr)
                    if iface_name:
                        _sym = self._symbols.get(vname)
                        if _sym is not None:
                            _sym.proc_interface = iface_name
                    if not is_ptr and vname not in dummy_names:
                        # Without POINTER the declaration names an EXTERNAL
                        # procedure and states its interface (F2018 R1512) —
                        # the same entity ``EXTERNAL :: name`` declares, so
                        # it is registered the same way: a GLOBAL procedure
                        # name.  ``is_procedure`` reads that global flag, and
                        # the ABI classifier reads ``is_external`` to know a
                        # reference to the name is a code address.
                        _g = self._symbols.lookup_global(vname)
                        if _g is None:
                            self._symbols.declare_global(
                                vname, HirSymbol(name=vname, cpp_name=vname,
                                                 is_external=True))
                        else:
                            _g.is_external = True
            return

        if var_type == "SAVE":
            self._collect_save_decl(stmt)
            return

        if var_type == "ASSOCIATE_TEMP":
            # A local the AST→HIR bridge minted for an ASSOCIATE expression
            # selector (F2018 11.1.3).  Its type is the selector expression's
            # type, not a declaration — ExprTypeResolutionPass fills it in —
            # so it must be registered WITHOUT the IMPLICIT fallback that the
            # regular path would apply to a typeless declaration.
            for sym in stmt.variables:
                vname = sym.name.lower()
                if vname:
                    self._add_or_update_symbol(vname,
                                               init_value=sym.init_value)
            return

        if var_type in ("IMPLICIT", "NAMELIST"):
            for sym in stmt.variables:
                vname = sym.name.lower()
                if not vname:
                    continue
                if var_type == "NAMELIST":
                    # A NAMELIST statement NAMES its objects; it does not
                    # declare them (F2018 R1202 — every name in the list is
                    # an existing entity, which may be reached by HOST
                    # association: ``namelist /INPUT/ nxc`` in a CONTAINS
                    # child naming its host's ``nxc``).  So this is a
                    # REFERENCE, and the entity it denotes is the one the
                    # host chain already holds — creating a current-scope
                    # symbol instead left the child naming an untyped
                    # variable of its own (measured: gap_dg_namelist_51's
                    # H008).  A name the chain does not answer is still
                    # registered, so the group is never silently short.
                    if self._symbols.get(vname) is not None:
                        continue
                self._add_or_update_symbol(vname)
            return

        if not var_type:
            # A TYPELESS ATTRIBUTE statement (``pointer :: sp``, ``target ::
            # t``): it declares its entities' ATTRIBUTES and nothing about
            # their type, so no implicit rule applies to the type here — an
            # entity with no other declaration takes its type from wherever
            # else it is declared (or from the implicit rule at its first
            # executable use, which is a different question).  Registering
            # the attributes is what makes ``sp`` a POINTER, and — combined
            # with an interface body of the same name — a PROCEDURE pointer
            # (F2018 8.5.16); dropping the statement left the symbol table
            # with no answer at all.
            for sym in stmt.variables:
                vname = sym.name.lower()
                if not vname:
                    continue
                self._add_or_update_symbol(vname)
                _s = self._symbols.get(vname)
                if _s is not None:
                    self._apply_decl_attributes(
                        _s, list(stmt.attributes or []))
                    _is_ptr_attr = any(
                        str(_a).strip().upper() == "POINTER"
                        for _a in (stmt.attributes or []))
                    # POINTER + a PROCEDURE declaration of the same name is
                    # a PROCEDURE POINTER whatever the order of the two
                    # statements (F2018 8.5.16): ``procedure(sub) :: pp``
                    # states the interface, ``pointer :: pp`` makes the
                    # entity a pointer.  ``proc_interface`` is where the
                    # PROCEDURE branch records the interface, and an
                    # interface BODY of this name states it just as well.
                    if _is_ptr_attr and (_s.proc_interface
                                         or vname in iface_names):
                        _s.is_proc_pointer = True
                        _s.is_external = True
                        _s.is_f90_pointer = False
            return

        # Regular type declaration (INTEGER, REAL, CHARACTER, TYPE, ...)
        for sym in stmt.variables:
            self._collect_regular_decl(
                sym, flags, stmt.kind, stmt.length, stmt.attributes)
            # A name this unit's INTERFACE block declares by an interface
            # BODY, or that carries the EXTERNAL attribute (a type-prefixed
            # ``REAL, EXTERNAL :: f`` states a function's result type), and
            # that ALSO carries the POINTER attribute is a PROCEDURE
            # POINTER: F2018 8.5.16 gives such a name a code address, and
            # the declaration is where its signature is written.  Both facts
            # are on this declaration's unit, so they are combined here
            # rather than re-derived by each consumer.  Without it the
            # regular path typed the name from the scalar type declaration
            # that preceded it (``REAL, EXTERNAL, POINTER :: fp``), which is
            # the RESULT type of the function it may point at — not the
            # object's storage (measured: gap_dg_proc_ptr_3's bare ``fp``).
            _vn = sym.name.lower()
            _attrs = {str(_a).strip().upper()
                      for _a in (stmt.attributes or [])}
            if _vn and "POINTER" in _attrs \
                    and ("EXTERNAL" in _attrs or _vn in iface_names):
                _s = self._symbols.get(_vn)
                if _s is not None:
                    # The ROLE only.  The symbol's TYPE stays what the
                    # declaration states — the RESULT type of the function
                    # the pointer may designate — because that is the type a
                    # call THROUGH it produces; the object's own STORAGE is
                    # the opaque code address, and the declaration site
                    # derives that from this very role
                    # (``stmt_hir._decl_resolve_cpp_type``).  Overwriting the
                    # type here made ``fp(2.5)`` an untyped expression.
                    _s.is_proc_pointer = True
                    _s.is_external = True
                    _s.is_f90_pointer = False

    def _collect_external_decl(self, stmt: HirDeclaration,
                               dummy_names: AbstractSet[str]) -> None:
        """Register EXTERNAL procedure names (global, except dummy args)."""
        for sym in stmt.variables:
            vname = sym.name.lower()
            if not vname:
                continue
            # EXTERNAL dummy arguments are procedures passed in by the caller
            # (function pointers) — a unit-local role, NOT a project-global
            # procedure.  Only non-param EXTERNAL names are cross-unit call
            # targets → global scope.
            if vname in dummy_names:
                _local = self._symbols.lookup_current(vname)
                if _local is not None:
                    _local.is_external = True
                continue
            _ex = self._symbols.lookup_global(vname)
            if _ex is None:
                self._symbols.declare_global(
                    vname, HirSymbol(name=vname, cpp_name=vname,
                                     is_external=True))
            else:
                _ex.is_external = True

    def _collect_save_decl(self, stmt: HirDeclaration) -> None:
        """Mark SAVE-declared variables."""
        for sym in stmt.variables:
            vname = sym.name.lower()
            if not vname:
                continue
            existing = self._symbols.get(vname)
            if existing:
                existing.is_save = True
            else:
                self._symbols[vname] = HirSymbol(
                    name=vname, cpp_name=vname, is_save=True)

    def _apply_decl_attributes(self, existing: HirSymbol,
                               attributes: List[str]) -> None:
        """Apply declaration attributes (SAVE/POINTER/TARGET/...) to a symbol.

        PARAMETER is recorded here, with the other declaration attributes,
        because it is a property of the DECLARATION and every later consumer
        needs it from the moment the symbol exists.  It used to be registered
        only by SaveParamPass (pass #33), so any consumer running before that
        pass saw an ordinary variable: the dimension-bound renderer (pass #15)
        treated a PARAMETER array as a runtime class and emitted ``kp(1)`` —
        a call on a bare C array — for ``REAL(8) :: A(KP(1))``.
        """
        for _a in attributes:
            _au = _a.upper()
            if _au == "PARAMETER":
                existing.is_parameter = True
            elif _au == "SAVE":
                existing.is_save = True
            elif _au == "POINTER":
                existing.is_f90_pointer = True
            elif _au == "TARGET":
                existing.is_f90_target = True
            elif _au == "ALLOCATABLE":
                existing.is_allocatable = True
            elif _au == "PRIVATE":
                existing.is_private = True
            elif _au == "PUBLIC":
                existing.is_public = True
            elif _au == "EXTERNAL":
                # ``LOGICAL, EXTERNAL :: SISNAN`` is the attribute spelling of
                # ``EXTERNAL SISNAN`` (slaqz1.f:142) — the same declaration the
                # statement form makes, so it must set the same flag.  Without
                # it the name was mangled to a same-named module procedure's
                # symbol (`__la_xisnan_MOD_sisnan`), which that module does not
                # define; see module_proc_owner.
                existing.is_external = True

    def _collect_regular_decl(self, sym: HirSymbol, flags: TypeMappingFlags,
                              kind: int, length: int,
                              attributes: List[str]) -> None:
        """Register one typed variable from a regular type declaration."""
        vname = sym.name.lower()
        if not vname:
            return
        # ast_to_hir resolved which declarations carry a real Fortran type:
        # meta declarations have fortran_type="" (flang R802 attr-spec).
        ft = sym.fortran_type
        # None until one of the three sources below supplies a type: the
        # derived-type branch, the symbol's own cpp_type, or the IMPLICIT
        # fallback — which always ends in a concrete CppType.
        cpp_type: Optional[CppType]
        if ft.startswith("TYPE(") and ft.endswith(")"):
            # ISO_C_BINDING's C_PTR / C_FUNPTR are TYPE(...) in the source but
            # not derived types — ``fortran_to_cpp_type`` maps them to the
            # opaque C pointer, and asking it here is what keeps this
            # producer from disagreeing with that one (a ``type(c_ptr) :: a(2)``
            # became ``f2c::array<c_ptr>``, a type nothing defines:
            # gap_dg_c_ptr_tests_16).  The recognition list is the mapping's
            # own, never a second spelling.
            from src.type_mapping import ISO_C_POINTER_TYPE_NAMES as _ISO_C_PTRS
            if ft[5:-1].strip().upper() in _ISO_C_PTRS:
                cpp_type = fortran_to_cpp_type(
                    FortranType.from_decl(ft, kind, length), flags)
            elif ft[5:-1].strip() == "*":
                # TYPE(*) — the ASSUMED-TYPE spec (F2018 R703): a placeholder
                # element (see ``assumed_type_element_type``).
                from src.type_mapping import assumed_type_element_type
                cpp_type = assumed_type_element_type()
            else:
                from src.abi.mangle import derived_type_name
                cpp_type = CppNamedType(name=derived_type_name(
                    ft[5:-1].strip().lower()))
        else:
            cpp_type = sym.cpp_type
            if cpp_type is None and ft:
                ft_obj = FortranType.from_decl(ft, kind, length)
                cpp_type = fortran_to_cpp_type(ft_obj, flags)
        if cpp_type is None:
            _rule_t = (self._implicit_rules.get(vname[0]) if vname
                       else ("REAL", 0)) or ("REAL", 0)
            _rule_t = _rule_t if isinstance(_rule_t, (tuple, list)) \
                else (_rule_t, 0)
            imp_type = _rule_t[0]
            imp_kind = _rule_t[1] if len(_rule_t) > 1 else 0
            cpp_type = fortran_to_cpp_type(
                FortranType.from_decl(imp_type, imp_kind or 0, 0), flags)

        # A declaration always lands in the current unit's scope, even when
        # the same name already exists globally (e.g. a COMMON member declared
        # by another unit) — otherwise this unit's declaration would only
        # update the global symbol and its scope lookup would fall back to an
        # implicit type.
        existing = self._symbols.lookup_current(vname)
        if existing is None:
            existing = HirSymbol(name=vname, cpp_name=vname)
            self._symbols.declare_current(vname, existing)
        _is_explicit_ft = bool(ft)
        if ft and _is_explicit_ft \
                and (not existing.fortran_type or existing.is_common):
            existing.fortran_type = ft
        _type_was_set = cpp_type and (
            existing.cpp_type is None
            or (existing.is_common and _is_explicit_ft)
            or _is_explicit_ft)
        if _type_was_set:
            existing.cpp_type = cpp_type
        if sym.is_array and not existing.is_array:
            existing.is_array = True
            existing.dimensions = sym.dimensions
        # The declaration's PARAMETER value belongs to the symbol exactly as its
        # type and array-ness do.  This function declares the symbol FIRST and
        # syncs the declaration's facts onto it, so a field that is not synced
        # is absent from the table — while the emitter, which reads the HIR
        # declaration, still carries it.  Dropping this one made the two
        # disagree: ``integer, parameter :: wp = 4`` emitted its initializer
        # but answered None to every table lookup that resolves a named
        # constant, so ``real(m, wp)`` never folded to its kind cast and left
        # ``wp`` in the emitted C++ with nothing declaring it.  The USE-imported
        # path (``module_use_pass``) already carried the value, which is why an
        # imported constant worked and a local one did not.
        if sym.init_value is not None and existing.init_value is None:
            existing.init_value = sym.init_value
        if sym.is_polymorphic:
            # ``CLASS(t)`` (F2018 R702): the declaration's own fact, synced
            # onto the name→attribute authority like every other one.  The
            # parser normalizes the type NAME to the equivalent ``TYPE(t)``
            # (the declared type is the same), so this flag is the only place
            # the polymorphism survives — and it is what makes the entity take
            # the tag-carrying descriptor (``runtime/f2c_class_desc.h``).
            existing.is_polymorphic = True
        self._apply_decl_attributes(existing, attributes)
        for _a in attributes:
            _au = _a.upper()
            if _au.startswith("INTENT("):
                existing.intent = _au[7:-1] if _au.endswith(")") else _au[7:]
                break
        # Sync explicit type/array-ness to the global COMMON layout symbol
        # (the unit-scope declaration is authoritative for the member).
        #
        # OUTSIDE the loop: it used to sit inside, after the INTENT branch, so
        # a declaration carrying NO attribute never reached it.  That is the
        # common case for a COMMON member typed on the line after the COMMON
        # statement (`COMMON /X/ A(100)` then `character*4 A`): the member was
        # registered with the IMPLICIT type and never corrected, leaving the
        # block's layout symbol INTEGER (hollerith_repeat: under -i8 its view
        # became arr<f2c_i8> and the string initializer no longer converted,
        # while under -i4 the same wrong view compiled by accident).
        self._sync_common_layout(existing, vname)

    def _sync_common_layout(self, existing: HirSymbol, vname: str) -> None:
        """Sync explicit type/array-ness to the global COMMON layout symbol."""
        if not existing.is_common:
            return
        _gsym = self._symbols.lookup_global(vname)
        if _gsym is None or _gsym is existing:
            return
        if _gsym.is_procedure:
            # A procedure symbol sharing the name must not inherit the COMMON
            # member's array-ness/type — its call sites resolve by procedure
            # identity (NASTRAN ISFT/AI).
            return
        if existing.cpp_type is not None:
            _gsym.cpp_type = existing.cpp_type
        if existing.is_array:
            _gsym.is_array = True
            _gsym.dimensions = existing.dimensions
        if existing.fortran_type:
            _gsym.fortran_type = existing.fortran_type

    def _add_or_update_symbol(self, name: str, **kwargs: Any) -> None:
        """Register a name DECLARED in the current unit's scope.

        Resolved with ``lookup_current``, not the host-association-aware
        ``get``: a DECLARATION is an entity of the scope that declares it, so
        a CONTAINS child declaring a name its host also declares creates the
        CHILD's own symbol (F2018 19.5.4 — the child's declaration is what a
        reference inside it resolves to).  Testing ``name in self._symbols``
        walked the host chain instead, found the HOST's entity and annotated
        THAT, leaving the child with no symbol of its own — so its
        ``PROCEDURE(sub), POINTER :: f`` dummy was invisible inside the
        child's own body (measured: gap_dg_proc_ptr_comp_24's
        ``o%f => f`` taking the address of a procedure that does not exist).
        """
        existing = self._symbols.lookup_current(name)
        if existing is not None:
            for k, v in kwargs.items():
                setattr(existing, k, v)
        else:
            self._symbols[name] = HirSymbol(name=name, cpp_name=name, **kwargs)
