"""
Implicit type resolution pass.

Fortran's implicit typing rules (I-N → INTEGER, A-H/O-Z → REAL, ...)
are applied here.  This pass walks all HIR units, collects IMPLICIT
statements, identifies undeclared variables, and assigns explicit
C++ types.  Reads from ``ctx.hir_units`` — no raw AST access.
"""

from __future__ import annotations
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult, flags_for_file
from src.symbol_table import ScopedSymbolTable
from src.diagnostics import Diagnostic, DiagnosticCollector, SourceLocation
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType,
)
from src.type_mapping import (
    TypeMappingFlags, fortran_rule_to_cpp_type, int_type_name,
)
from src.abi.mangle import safe_ident
from src.hir.nodes import (
    HirDeclaration, HirStmt,
    HirAssignment, HirCall, HirFunctionCall, HirDoLoop,
    HirDataStmt, HirIoStmt, HirIf, HirArithmeticIf,
    HirSelectCase, HirWhere, HirForall, HirAllocate, HirDeallocate,
    HirPointerAssignment, HirEquivStmt, HirVariable, HirBinaryOp,
    HirUnaryOp, HirArrayRef, HirSubstringRef, HirMemberAccess,
    HirImpliedDo, HirSymbol, HirCase, HirElseIf, HirElsewhere,
    HirUseStmt,
    CONSTRUCT_BODY_ATTRS, hir_expr_positions,
)
from src.hir.implicit import (
    collect_implicit_rules,
)
from src.hir.nodes import HirUnit
from src.intrinsics import intrinsic_module_entity


# Identifier token inside a symbolic dimension bound (``n``, ``7*ndofl``).
# The bound is raw expression TEXT, so the names in it are read token by
# token rather than requiring the whole bound to be one identifier.
_EXTENT_IDENT_RE = re.compile(r"[A-Za-z_]\w*")


class ImplicitResolverPass(Pass):
    """Resolve implicit types for all Fortran variables.

    Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
    """

    name = "implicit-resolver"
    description = "Apply Fortran implicit typing rules (I-N→INTEGER, etc.)"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "hir_units", "_cray_pointer_map",
                          "module_use_map"}
    produces: Set[str] = {"implicit_types", "global_symbols"}

    def __init__(self) -> None:
        self._dc = DiagnosticCollector()
        # The scoped symbol table of the current run — the authority for
        # "is the object on the left of ``=>`` a PROCEDURE pointer?"
        # (``_proc_designator_names``).
        self._gs: Any = None
        # ``{type name: HirStructureDef}`` for this run — the declaration a
        # procedure-pointer COMPONENT is asked of (``hir.struct_members``).
        # Built once from the HIR this pass already walks; no pass-aware
        # reader exists yet at pass 6 (expressions are typed at pass 28).
        self._struct_defs: dict = {}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        self._gs = ctx.global_symbols
        from src.hir.struct_members import structure_defs as _sdefs
        self._struct_defs = _sdefs(ctx.hir_units)
        cray_ptr_names = self._collect_cray_ptr_names(ctx)

        implicit_types: Dict[tuple, Dict[str, CppType]] = {}
        # Implicit types for function-call target names (separate from
        # implicit VARIABLES: a function-call name is a procedure, so its type
        # must not feed build_implicit_decls and become a local variable decl).
        func_call_types: Dict[tuple, Dict[str, CppType]] = {}
        h_units = ctx.hir_units or []

        # Per-unit EXTERNAL declarations — ``_resolve_hir_unit`` collects them
        # alongside the implicit types (see the write-back loop below).
        external_names_by_unit: Dict[tuple, Set[str]] = {}
        # ``module_use_map`` lives on the untyped PassContext as
        # ``Dict[str, Any]``; its real shape is the ModuleUsePass authority's
        # ``Dict[Tuple[str, str], List[str]]`` (file_id, unit_name) →
        # imported local names.
        use_imported: Dict[Tuple[str, str], Set[str]] = {
            key: set(names)
            for key, names in (ctx.module_use_map or {}).items()}
        for hu in h_units:
            file_flags = flags_for_file(ctx, hu.file_id)
            flags = TypeMappingFlags(
                int_width=file_flags.int_width,
                real_width=file_flags.real_width,
                name_suffix=ctx.name_suffix,
                compiler=file_flags.compiler,
            )
            self._resolve_hir_unit(hu, implicit_types, func_call_types, flags,
                                   cray_ptr_names, external_names_by_unit,
                                   use_imported)

        ctx.implicit_types = implicit_types

        # ── Write implicit types into ctx.global_symbols (per unit scope) ──
        gs = ctx.global_symbols
        self._write_implicit_types(gs, implicit_types, external_names_by_unit,
                                   h_units)

        # ── Write implicit function-call return types into global_symbols ──
        self._write_func_call_types(gs, func_call_types)
        gs.set_current_unit(None)

        # ── Resolve function return types using IMPLICIT rules ──
        self._resolve_function_return_types(h_units, ctx)

        return PassResult.success(input_data, diagnostics=self._dc)

    @staticmethod
    def _collect_cray_ptr_names(ctx: PassContext) -> Set[str]:
        """Cray pointer variables always hold addresses → INTEGER (f2c_i8)."""
        cray_ptr_names = set()
        for ptr_name in (ctx._cray_pointer_map or {}).values():
            if ptr_name:
                cray_ptr_names.add(ptr_name.lower())
        # Also collect from pointee symbols (CrayPointerResolverPass marks them)
        for _sym in (ctx.global_symbols
                     if ctx.global_symbols is not None else {}).values():
            _cpn = getattr(_sym, 'cray_pointer_name', None)
            if _cpn:
                cray_ptr_names.add(_cpn.lower())
        return cray_ptr_names

    def _write_implicit_types(self, gs: ScopedSymbolTable,
                              implicit_types: Dict[tuple, Dict[str, CppType]],
                              external_names_by_unit: Dict[Tuple[str, str], Set[str]],
                              h_units: Optional[List[Any]] = None,
                              ) -> None:
        """Write per-unit implicit types into global_symbols (unit scope)."""
        _units_by_key = {(_hu.file_id, _hu.name.lower()): _hu
                         for _hu in (h_units or [])}
        for (file_id, uname), var_types in implicit_types.items():
            gs.set_current_unit(uname, file_id=file_id or "")
            unit_external = external_names_by_unit.get((file_id, uname), set())
            # The procedures this unit can SEE: every ``USE`` it writes
            # contributes its module's own procedures.  Read from the unit's
            # body (the statement that states the import) against the
            # module's OWN scope (the table that states what it exports) —
            # never from the project-wide procedure set, which also holds
            # the sibling units of this same file.
            unit_visible_procs: Set[str] = set()
            _hunit = _units_by_key.get((file_id, uname))
            if _hunit is not None:
                for _st in (getattr(_hunit, 'body', None) or []):
                    if not isinstance(_st, HirUseStmt):
                        continue
                    _mod = (getattr(_st, 'module_name', '') or '').lower()
                    if not _mod:
                        continue
                    for _cand in var_types.keys():
                        if gs.is_procedure(_cand) and gs.lookup_in_unit(
                                _mod, _cand, file_id=file_id) is not None:
                            unit_visible_procs.add(_cand)
            for vname, cpp_type in var_types.items():
                self._write_unit_implicit_var(
                    gs, vname, cpp_type, unit_external,
                    visible_procs=unit_visible_procs)

    def _write_unit_implicit_var(self, gs: ScopedSymbolTable, vname: str,
                                 cpp_type: CppType,
                                 unit_external: Set[str],
                                 visible_procs: Optional[Set[str]] = None
                                 ) -> None:
        """Mint/type one unit-scope implicit variable symbol.

        Resolve against THIS unit's scope only: a bare ``lookup()`` would
        fall back to the global scope and let a same-named global symbol
        (procedure, COMMON member, another unit's entity) absorb this unit's
        implicit type.  An implicit variable is private to its program unit.
        """
        sym = gs.lookup_current(vname)
        if sym is not None:
            if sym.cpp_type is None:
                sym.cpp_type = cpp_type
            return
        # A global entity (module variable, cross-unit storage) that is NOT
        # a procedure must not be shadowed by a unit-local implicit symbol —
        # the unit sees it through USE / host association.
        glob = gs.lookup_global(vname)
        if glob is not None and not glob.is_common \
                and not gs.is_procedure(vname):
            if glob.cpp_type is None:
                glob.cpp_type = cpp_type
            return
        # EXTERNAL is a per-unit declaration (flang R802 attr-spec): the
        # global-scope is_external flag aggregates every unit's declarations
        # and is NOT the authority for THIS unit.  The unit's own EXTERNAL
        # declaration is the semantic authority.
        if vname in unit_external:
            return
        # A name the table records as a PROCEDURE this unit can SEE denotes
        # that procedure, never a datum (F2018 7.8: implicit typing applies
        # to data entities).  Minting one here made a module procedure
        # written as an ACTUAL argument ("call recsum(a, b, test1, sumInts)")
        # a unit-local REAL, so the call passed the address of that variable
        # to a procedure dummy instead of the entry point, and the callee
        # jumped through it (measured: gap_dg_interface_25 SIGSEGV).
        #
        # VISIBILITY is the authority, not the project-wide name set.  A
        # procedure is visible here only when a ``USE`` this unit writes
        # brings it in — that import is what makes the bare name denote the
        # module's procedure.  A name that merely happens to match ANOTHER
        # unit's procedure symbol, with nothing bringing it into scope, is
        # this unit's own datum.  Reading the global flag made
        # ``SUBROUTINE CASE`` in one unit retract ``DATA CASE / 4HCASE /``
        # in a sibling unit of the same file, so the initializer was emitted
        # against a name nothing declared (measured:
        # gap_variable_shadow_subroutine, "assignment of function
        # 'void case_(void*)'").
        if vname in (visible_procs or set()):
            return
        sym = HirSymbol(name=vname, cpp_name=safe_ident(vname),
                        cpp_type=cpp_type, used_as_variable=True)
        gs[vname] = sym

    def _write_func_call_types(self, gs: ScopedSymbolTable,
                               func_call_types: Dict[tuple, Dict[str, CppType]]) -> None:
        """Write implicit function-call return types into global_symbols.

        Functions defined in the conversion already get their return type
        from their own definition; only external call targets need the
        calling unit's implicit typing, which ForwardDeclPass reads back via
        ``sym.cpp_type``.
        """
        for (file_id, uname), f_types in func_call_types.items():
            gs.set_current_unit(uname, file_id=file_id or "")
            for fname, cpp_type in f_types.items():
                if gs.is_function(fname):
                    continue
                sym = gs.lookup(fname)
                if sym is None:
                    sym = HirSymbol(name=fname, cpp_name=safe_ident(fname),
                                    cpp_type=cpp_type)
                    gs[fname] = sym
                elif sym.cpp_type is None:
                    sym.cpp_type = cpp_type

    @staticmethod
    def _resolve_function_return_types(h_units: List[HirUnit],
                                       ctx: PassContext) -> None:
        """Resolve FUNCTION return types using IMPLICIT rules (I-N etc.).

        A FUNCTION's return type is set by the unit's OWN implicit rules —
        an ``IMPLICIT REAL*8 (A-H,O-Z)`` in the function's body must give
        it an r8 return.  Round-9 F2 threaded the kind into per-unit rules
        for VARIABLES; this is the sibling FUNCTION-return consumer (audit
        round-10 F2-A).  It reads the same ``collect_implicit_rules`` walk
        as the variable path and delegates to ``_fort_str_to_cpp`` so a
        kind-typed rule is never silently demoted.
        """
        # A CONTAINS child is a procedure in its own right (F2018 15.6.2.2):
        # its result type follows the CHILD's own implicit rules exactly as a
        # top-level function's does.  The child path in the lowering
        # (_lower_one_contained) declares ``_ret_<name>_`` only when this
        # answer exists, while its body already writes that name through
        # ``_ret_var_name`` — skipping children left one side of that pair
        # naming an undeclared variable.
        pending = list(h_units)
        for hu in pending:
            pending.extend(getattr(hu, 'contains', []) or [])
            if hu.kind.name != 'FUNCTION' or hu.return_type is not None \
                    or not hu.name:
                continue
            file_flags = flags_for_file(ctx, hu.file_id)
            flags = TypeMappingFlags(
                int_width=file_flags.int_width,
                real_width=file_flags.real_width,
                name_suffix=ctx.name_suffix,
                compiler=file_flags.compiler,
            )
            rules, _is_none = collect_implicit_rules(hu)
            # With a RESULT clause, the function's type follows the RESULT
            # variable, not the function name (F2008 12.6.2.2): ``FUNCTION
            # IG() RESULT(RES)`` where RES is implicitly REAL is a REAL
            # function even though 'i' → INTEGER (audit round 12 F2).
            # ``hu.result_name`` is the (lowercased) RESULT variable name.
            type_name = hu.result_name or hu.name
            first = type_name[0].lower()
            fort_type = rules.get(first, ("REAL", 0))
            hu.return_type = ImplicitResolverPass._fort_str_to_cpp(fort_type,
                                                                   flags)

    def _resolve_hir_unit(self, hu: HirUnit,
                           result: Dict[tuple, Dict[str, CppType]],
                           func_result: Dict[tuple, Dict[str, CppType]],
                           flags: TypeMappingFlags,
                           cray_ptr_names: Optional[Set[str]] = None,
                           external_result: Optional[Dict[Tuple[str, str], Set[str]]] = None,
                           use_imported: Optional[Dict[Tuple[str, str], Set[str]]] = None,
                           host_declared: Optional[Set[str]] = None,
                           host_rules: Optional[Dict[str, Tuple[str, int]]] = None,
                           host_implicit_none: bool = False,
                           host_procs: Optional[Set[str]] = None,
                           host_implicit_candidates: Optional[Set[str]] = None
                           ) -> None:
        """Resolve implicit types for a single HIR unit.

        ``host_implicit_candidates`` names the implicitly typed entities the
        HOST's own body uses.  They become host associated for THIS unit only
        if this unit does not assign them: gfortran answers `dimension y(n)`
        inside a contained function with the host's `n` when the child only
        READS it, and with the child's own when the child writes it (both
        measured — see the caller's comment).  Without this a child that only
        reads the host's implicit extent minted its own zero-initialised one
        and the array came out zero-length (gap_dg_pr98016).
        """
        key = (hu.file_id, hu.name.lower())
        if cray_ptr_names is None:
            cray_ptr_names = set()
        if external_result is None:
            external_result = {}
        if host_declared is None:
            host_declared = set()
        if host_procs is None:
            host_procs = set()
        if host_implicit_candidates is None:
            host_implicit_candidates = set()

        # IMPLICIT typing is HOST ASSOCIATED (F2018 19.3.1): a CONTAINS
        # child is typed by its host's rules for letters it does not itself
        # redeclare, and a host's IMPLICIT NONE applies inside it.
        rules, is_implicit_none = collect_implicit_rules(
            hu, host_rules, host_implicit_none)
        # A CHARACTER rule may state its length as a specification
        # expression (``IMPLICIT CHARACTER(LEN(ouch)) (X)``, F2018 R865).
        # The parser cannot fold it (it has no symbol table) and marks it,
        # so it is folded HERE, where the names it mentions have their
        # lengths — before any entity is typed.
        rules = self._resolve_rule_lengths(hu, rules)

        if is_implicit_none:
            # Same-named units of one file share ONE symbol-table scope by
            # design (``ScopedSymbolTable.enter_scope``: "its declarations
            # must not replace the outer unit's"), so this entry must not
            # CLEAR what an enclosing same-named unit published — that
            # erased the host's implicit variables and the H007 gate then
            # reported them unresolved.
            result.setdefault(key, {})
            func_result.setdefault(key, {})
            external_result.setdefault(key, set())
            # IMPLICIT NONE units mint nothing, but their CONTAINS children
            # still see the host's declared names via host association —
            # pass them down so a child never re-mints a host dummy as an
            # implicit local (e.g. a CHARACTER*(*) host param → f2c_real).
            #
            # USE imports belong in that set too.  ``module_use_map`` is keyed
            # by the USING unit (``(file, 'kh')``), so a CONTAINS child
            # (``(file, 'touch')``) never finds its own entry — the lookup
            # misses and the name is treated as undeclared.  Without the
            # imports here a child of a module that does ``USE kg, ONLY : NW``
            # minted its own ``f2c_i4 nw = {0};``, shadowing kg's constant
            # (round-25 audit, F1).
            declared, _ = self._collect_declared_names(hu)
            declared |= (use_imported or {}).get(key, set())
            # The host's PROCEDURES cross the same way as its variables: a
            # child naming one at a procedure dummy is host associated, not
            # an implicitly typed variable (see the sibling note below).
            _none_procs = self._collect_defined_procs(hu) | host_procs
            # NAMES THIS UNIT ITSELF USES, even implicitly typed, are host
            # associated to its children: F2018 19.3.1 binds a name the child
            # refers to when the HOST's scope has the entity, and an implicit
            # name the host assigns IS such an entity.  Measured on gfortran:
            #
            #   program p ; n = 3 ; print *, func(1.0)
            #   contains
            #     function func(x) result (y) ; dimension y(n)
            #
            # `n` is implicitly typed in the program and `func`'s result
            # shape reads it; minting a child-local `n = 0` made the result
            # zero-length (gap_dg_pr98016).
            #
            # Only names THIS unit's own body USES travel: an implicit name
            # mentioned solely inside a SIBLING child belongs to that child,
            # and propagating it made two children share one object
            # (gap_dg_array_constructor_16, see e3ee555cf).
            for child in getattr(hu, 'contains', []):
                self._resolve_hir_unit(child, result, func_result, flags,
                                       cray_ptr_names, external_result,
                                       use_imported,
                                       host_declared=host_declared | declared,
                                       host_procs=_none_procs)
            return

        declared, unit_external = self._collect_declared_names(hu)
        # USE-imported names (converted-module variables) are typed by the
        # defining module, never minted as implicit locals (MYSTRAN
        # EIG_GIV_MGIV: USE PARAMS, ONLY EPSIL — EPSIL(1) is a module array,
        # not an implicit local).
        declared |= (use_imported or {}).get(key, set())
        # Host-association names: a CONTAINS child sees its host unit's
        # declared names (dummies and locals) through host association, so
        # they must never be minted as implicit locals in the child — that
        # would shadow the host dummy with a wrong type (e.g. a CHARACTER*(*)
        # host param minted as implicit REAL, making ``s(i:i)`` lower to
        # ``f2c_real.slice``).  Pass the accumulated host declarations down.
        declared |= host_declared
        # …and a child sees the host's PROCEDURES the same way: a host
        # CONTAINS child named at a procedure dummy is not an implicitly
        # typed VARIABLE (F2018 14.6.1 makes it host associated).  Without
        # this a ``procedure(integer) :: x`` set to the host's ``hello``
        # minted ``f2c_r4 hello = {0};`` inside the child, shadowing the
        # lambda (measured: gap_dg_proc_ptr_5).
        _own_procs = self._collect_defined_procs(hu) | host_procs

        all_refs: Set[str] = set()
        first_locs: Dict[str, SourceLocation] = {}
        func_call_names: Set[str] = set()
        self._collect_var_refs_from_body(hu.body, all_refs, func_call_names,
                                         first_locs)

        # The host's implicitly typed names bind here ONLY where this unit
        # does not assign them.  Measured on gfortran 15.2: a contained
        # function reading the host's `n` in `dimension y(n)` gets extent 3,
        # while one that assigns `n` first gets its own.  So a name this unit
        # WRITES is dropped from the candidates and minted as its own local,
        # and a name it only reads stays host associated.
        if host_implicit_candidates:
            declared |= (host_implicit_candidates
                         - self._assigned_names_in_body(hu.body))

        unit_types = self._type_undeclared_vars(
            all_refs, declared, func_call_names, unit_external,
            rules, flags, cray_ptr_names, hu, first_locs,
            unit_defined_procs=_own_procs,
            designator_only=self._proc_designator_names(
                hu, self._gs, self._struct_defs))
        self._type_implicit_params(hu, unit_types, rules, flags)
        # A name that is already DECLARED — in this unit, or in a host or
        # module it is associated with — has a binding of its own, and
        # implicit typing does not apply to it (F2018 7.8.1 applies to names
        # with no declaration).  Minting a return type for it wrote a symbol
        # into the USING unit's scope that shadowed the imported entity: a
        # contained procedure's ``chk_(i)`` (``chk_ => chk`` from a module)
        # became an implicitly typed REAL and the member access through it
        # left the unit untyped (measured:
        # gap_dg_derived_comp_array_ref_4).
        func_types = self._type_func_call_names(
            func_call_names - declared, rules, flags)

        # MERGE, not replace: two same-named units in one file (a CONTAINS
        # child shadowing its host's procedure of the same name) share one
        # symbol-table scope keyed by ``(file_id, unit_name)``, so each must
        # contribute its implicit variables to that one scope.  Replacing
        # kept only the child's and dropped the host's — ``X = 1.0`` in the
        # outer function then resolved to no symbol (H007).
        result.setdefault(key, {}).update(unit_types)
        func_result.setdefault(key, {}).update(func_types)
        external_result.setdefault(key, set()).update(unit_external)

        # A child does NOT inherit the host's IMPLICITLY-typed names.
        # F2018 19.3.1 host association binds a name the child REFERS TO when
        # the host DECLARES it; an implicitly typed name has no declaration
        # anywhere, so each unit that uses it has its own.  Measured against
        # gfortran 15.2 on this exact shape —
        #
        #   program p
        #     INTEGER, PARAMETER :: jmin(1:10) = (/ (i, i = 1, 10) /)
        #     integer ii
        #   contains
        #     subroutine one ; ii = 99 ; end      ! declared host name: shared
        #     subroutine two ; ii = 0 ; call one
        #                      if (i /= 0) stop 1  ! implicit host name: NOT
        #   end
        #
        # ``ii`` reads 99 in ``two`` (host association) while ``i`` stays 0
        # (its own local).  Passing ``unit_types`` down made the child reuse
        # the host's storage for ``i``, so ``one``'s store was visible in
        # ``two`` (measured: gap_dg_array_constructor_16, STOP 1).
        #
        # The DECLARED names still travel: that is the host association the
        # rule is about, and the case that motivated the old propagation
        # (gap_dg_pr98016) assigns its host ``n`` through a normal statement —
        # ``n = 3`` — which is still an implicit HOST local the child reads…
        # but only if the child does not also assign it.  The two claims are
        # therefore not both true of one spelling, and the measured behaviour
        # above is the one the reference states, so it decides.
        # A name the HOST's own body uses, typed implicitly, is a CANDIDATE
        # for host association: gfortran answers the two shapes differently,
        # and the difference is whether the CHILD writes it (measured on
        # gfortran 15.2):
        #
        #   host `n = 3`; child `dimension y(n)`          -> y has extent 3
        #   host `n = 3`; child `n = 7; print *, n`       -> prints 7
        #
        # A read-only child sees the host's entity (F2018 19.3.1: the host's
        # scope has it); a child that assigns it has its own.  So the
        # candidates travel and the CHILD drops the ones it writes — see
        # `_host_implicit_candidates` below.
        _host_used: Set[str] = set()
        self._collect_var_refs_from_body(hu.body, _host_used)
        for child in getattr(hu, 'contains', []):
            self._resolve_hir_unit(child, result, func_result, flags,
                                    cray_ptr_names, external_result,
                                    use_imported,
                                    host_declared=declared,
                                    host_rules=rules,
                                    host_implicit_none=is_implicit_none,
                                    host_procs=host_procs | _own_procs,
                                    host_implicit_candidates=(
                                        (host_implicit_candidates or set())
                                        | (_host_used - declared)))

    @staticmethod
    def _collect_implicit_rules(hu: HirUnit) -> Tuple[Dict[str, Tuple[str, int]], bool]:
        """Collect IMPLICIT rules from HIR declarations (single shared walk)."""
        return collect_implicit_rules(hu)

    def _resolve_rule_lengths(self, hu: HirUnit,
                              rules: Dict[str, Tuple]) -> Dict[str, Tuple]:
        """Fold each CHARACTER rule's non-constant LENGTH into an integer.

        ``IMPLICIT CHARACTER(<length-spec>) (letter-spec-list)`` allows the
        length to be any specification expression of the scoping unit
        (F2018 R865 / C868): ``IMPLICIT CHARACTER(LEN(ouch)) (X)`` makes
        every X-name exactly as long as ``ouch``'s result, and
        ``IMPLICIT CHARACTER(LEN(x)+1) (Y)`` one character more than ``x``.
        The parser folds only literals; anything else arrives as the rule's
        third element (``len_spec`` — the same two spellings a DECLARATION
        carries: a ``LEN(name)`` inquiry, or an unresolved expression tree).

        The answer is this unit's own: a declared entity's CHARACTER length,
        or — for a name with no declaration — the implicit rule its first
        letter takes (which is what types it), so ``LEN(x)+1`` resolves once
        x's own rule does.  The rules are folded to a fixed point for that
        reason.  A specifier still unresolvable after that keeps the
        assumed-length marker the parse left: the entity then takes its
        length from wherever it is used, exactly as ``CHARACTER(LEN=*)``
        does — never a silently wrong constant width.
        """
        def _length_of_name(name: str, lens: Dict[str, int]) -> Optional[int]:
            if not name:
                return None
            known = lens.get(name.lower())
            if known is not None:
                return known
            # No declaration: the name is typed by its first letter's rule,
            # so that rule's resolved length (if any) IS its length.
            rule = rules.get(name[:1].lower())
            if rule is not None and len(rule) >= 2 \
                    and isinstance(rule[1], int) and rule[1] > 0:
                return rule[1]
            return None

        def _fold(expr: Any, lens: Dict[str, int]) -> Optional[int]:
            from src.hir.nodes import HirLiteral as _Lit
            if expr is None:
                return None
            if isinstance(expr, _Lit):
                return expr.value if isinstance(expr.value, int) else None
            if isinstance(expr, HirVariable):
                return _length_of_name(expr.name, lens)
            if isinstance(expr, HirFunctionCall) \
                    and (expr.name or "").upper() == "LEN" \
                    and len(expr.args) == 1:
                arg = expr.args[0]
                inner = arg.expr if hasattr(arg, 'expr') else arg
                if isinstance(inner, _Lit) and isinstance(inner.value, str):
                    return len(inner.value)
                if isinstance(inner, HirVariable):
                    return _length_of_name(inner.name, lens)
                return None
            if isinstance(expr, HirBinaryOp):
                left = _fold(expr.left, lens)
                right = _fold(expr.right, lens)
                if left is None or right is None:
                    return None
                op = (expr.op or "").strip()
                if op == "+":
                    return left + right
                if op == "-":
                    return left - right
                if op == "*":
                    return left * right
                if op == "/" and right:
                    return left // right
                return None
            if isinstance(expr, HirUnaryOp) and (expr.op or "").strip() == "-":
                negated = _fold(expr.operand, lens)
                return None if negated is None else -negated
            return None

        pending = [k for k, r in rules.items()
                   if len(r) >= 3 and isinstance(r[2], dict)]
        if not pending:
            return rules
        # CHARACTER lengths this unit STATES, by name: a declaration's own
        # length, and the unit's own name when it is a CHARACTER function
        # (``LEN(ouch)`` inside ``ouch`` asks that function's result length).
        lens: Dict[str, int] = {}
        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if not (stmt.var_type or "").upper().startswith("CHARACTER"):
                continue
            if not stmt.length or stmt.length < 1 \
                    or stmt.length_name or stmt.length_expr is not None:
                continue
            for sym in stmt.variables:
                if sym.name:
                    lens[sym.name.lower()] = stmt.length
        from src.cpp_ir.cpp_types import CppStringType as _StrT
        _ret_t = getattr(hu, 'return_type', None)
        if hu.name and isinstance(_ret_t, _StrT) and _ret_t.length > 0:
            lens[hu.name.lower()] = _ret_t.length
        out = dict(rules)
        changed = True
        while changed and pending:
            changed = False
            for letter in list(pending):
                spec = out[letter][2]
                value: Optional[int] = None
                if spec.get("name"):
                    if spec.get("inquiry"):
                        value = _length_of_name(spec["name"], lens)
                else:
                    value = _fold(spec.get("expr"), lens)
                if value is None or value < 0:
                    continue
                out[letter] = (out[letter][0], value)
                pending.remove(letter)
                changed = True
        return out

    @staticmethod
    def _collect_declared_names(hu: HirUnit) -> Tuple[Set[str], Set[str]]:
        """Collect this unit's declared variable names and EXTERNAL names."""
        declared: Set[str] = set()
        unit_external: Set[str] = set()
        for p in hu.params:
            if p.name and not p.is_alternate_return:
                declared.add(p.name.lower())
        if hu.name:  # the function name can be used as the return variable
            declared.add(hu.name.lower())
        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration):
                continue
            # EXTERNAL is a per-unit declaration: record the names THIS unit
            # declares as external procedures (meta, not typed variables).
            if stmt.var_type == "EXTERNAL":
                for sym in stmt.variables:
                    if sym.name:
                        unit_external.add(sym.name.lower())
                continue
            # COMMON members are still typed variables (implicit typing
            # applies); every other meta keyword (PARAMETER/IMPLICIT/SAVE/
            # DIMENSION/EXTERNAL/NAMELIST) is skipped via is_meta.
            if stmt.var_type == "COMMON":
                for sym in stmt.variables:
                    if sym.name:
                        declared.add(sym.name.lower())
            elif stmt.var_type == "PROCEDURE":
                # ``PROCEDURE(iface) :: p`` declares a procedure pointer (or
                # a procedure dummy): an entity that is never implicitly
                # typed.  It is a meta statement (its keyword is not a
                # Fortran type), so the generic branch below would skip it —
                # leaving ``p`` to be minted as an implicit local, which the
                # later procedure-actual drop then retracts and the H007
                # gate reports as resolving to nothing.
                for sym in stmt.variables:
                    if sym.name:
                        declared.add(sym.name.lower())
            elif not stmt.is_meta:
                for sym in stmt.variables:
                    if sym.name:
                        declared.add(sym.name.lower())
        return declared, unit_external

    @staticmethod
    def _collect_defined_procs(hu: HirUnit) -> Set[str]:
        """Names THIS unit defines as procedures.

        A Fortran statement function (``AND(I,J) = ANDF(I,J)``) is a procedure
        definition.  ``StatementFunctionPass`` marks it on the HIR as a
        ``HirAssignment`` with ``is_stmt_func=True`` whose ``target`` is the
        ``HirArrayRef`` carrying the dummy arguments, so the definition is
        readable straight off the body.  The unit's own CONTAINS children are
        procedures of this unit too.

        This exists because "is this name a variable or a procedure" cannot be
        answered from the name: ``AND`` and ``OR`` are Fortran intrinsics *and*
        the statement functions gap_xfldef defines, and ``PRESENT`` is an
        intrinsic that must never be minted as a variable when called.  The
        program's own definitions decide.
        """
        procs: Set[str] = set()
        for stmt in (getattr(hu, 'body', None) or []):
            if not (isinstance(stmt, HirAssignment)
                    and getattr(stmt, 'is_stmt_func', False)):
                continue
            _target = getattr(stmt, 'target', None)
            _n = getattr(_target, 'name', '')
            if isinstance(_n, str) and _n:
                procs.add(_n.lower())
        for child in (getattr(hu, 'contains', None) or []):
            if getattr(child, 'name', ''):
                procs.add(child.name.lower())
        return procs

    @staticmethod
    def _proc_designator_names(hu: HirUnit, gs: Any,
                               defs: Any = None) -> Set[str]:
        """Names written as the TARGET of a procedure-pointer assignment.

        ``p => abs`` associates the pointer p with the procedure ABS
        (F2018 10.2.4): the right-hand side is a procedure DESIGNATOR, not a
        data reference, so it has no variable type to infer — even when the
        name is an intrinsic's (ABS) or a procedure defined elsewhere.  The
        declaration walk counts it as a referenced name (it is one), so the
        fact that separates the two readings is asked of the symbol table
        here: the object on the left of ``=>`` is a procedure pointer.
        Typing it as an implicit variable minted ``f2c_r4 abs_ = {0}`` and
        made the association take that phantom local's address
        (gap_dg_proc_ptr_6).
        """
        if gs is None:
            return set()
        out: Set[str] = set()
        # The LHS is resolved in ITS OWN unit's scope: a procedure-pointer
        # dummy is declared by the CONTAINS child that owns it, so reading
        # the name from whichever scope happens to be current answers
        # nothing (and the walk below descends into children).
        _saved = gs.current_unit_context()
        gs.set_current_unit(hu.name.lower() if hu.name else None,
                            file_id=hu.file_id or "")
        try:
            out |= ImplicitResolverPass._designators_in_body(
                getattr(hu, 'body', None), gs, defs)
        finally:
            gs.set_current_unit_context(_saved)

        for child in getattr(hu, 'contains', None) or []:
            out |= ImplicitResolverPass._proc_designator_names(child, gs,
                                                              defs)
        return out

    @staticmethod
    def _designators_in_body(body: Any, gs: Any, defs: Any = None
                             ) -> Set[str]:
        """The procedure DESIGNATOR names of one unit body (see above)."""
        out: Set[str] = set()

        def _walk(stmts: Any) -> None:
            for stmt in stmts or []:
                if not isinstance(stmt, HirStmt):
                    continue
                if isinstance(stmt, HirPointerAssignment):
                    _lhs = (getattr(stmt, 'pointer_name', '') or '').lower()
                    _sym = gs.lookup(_lhs) if _lhs else None
                    # A MEMBER target (``x%p => cos``) names no variable: the
                    # object on the left is a procedure-pointer COMPONENT.
                    # Its declaration is what says so, and this pass runs
                    # BEFORE any expression is typed (pass 6; the typer is
                    # pass 28), so ``pointer_target.cpp_type`` is still None
                    # here and cannot answer — reading it made every such
                    # assignment look like a data one, the RHS ``cos`` was
                    # then counted as a variable reference and implicitly
                    # typed, and the association stored the address of that
                    # phantom local (measured: gap_dg_proc_ptr_comp_45,
                    # ``template%obs1_int => cos`` SIGSEGV at a stack address).
                    from src.hir.struct_members import (
                        member_is_procedure_pointer as _mpp)
                    _pt = getattr(stmt, 'pointer_target', None)
                    # The base's DECLARED type, read from the SYMBOL TABLE:
                    # an expression node carries no type until the typer runs
                    # (pass 28), but the symbol's ``cpp_type`` is recorded by
                    # the declaration walk that already ran.
                    _base = getattr(_pt, 'target', None)
                    _base_nm = (getattr(_base, 'name', '') or '').lower()
                    _base_sym = gs.lookup(_base_nm) if _base_nm else None
                    _member_proc = bool(
                        _pt is not None and getattr(_pt, 'member', None)
                        and _mpp(defs or {},
                                 getattr(_base_sym, 'cpp_type', None),
                                 _pt.member))
                    if _member_proc or (
                            _sym is not None
                            and getattr(_sym, 'is_proc_pointer', False)):
                        _tgt = getattr(stmt, 'target', None)
                        if isinstance(_tgt, HirVariable) and _tgt.name:
                            out.add(_tgt.name.lower())
                for _attr in CONSTRUCT_BODY_ATTRS:
                    _blk = getattr(stmt, _attr, None)
                    if isinstance(_blk, list):
                        _walk(_blk)

        _walk(body)
        return out

    def _type_undeclared_vars(self, all_refs: Set[str], declared: Set[str],
                              func_call_names: Set[str],
                              unit_external: Set[str],
                              rules: Dict[str, Tuple[str, int]],
                              flags: TypeMappingFlags,
                              cray_ptr_names: Set[str], hu: HirUnit,
                              first_locs: Dict[str, SourceLocation],
                              unit_defined_procs: Optional[Set[str]] = None,
                              designator_only: Optional[Set[str]] = None
                              ) -> Dict[str, CppType]:
        """Compute implicit types for undeclared variables (Step 4)."""
        _defined_procs = unit_defined_procs or set()
        _designators = designator_only or set()
        unit_types: Dict[str, CppType] = {}
        for vname in sorted(all_refs):
            if vname in declared or vname in func_call_names:
                continue
            if vname in _designators:
                # A procedure DESIGNATOR, not a variable (see
                # ``_proc_designator_names``): implicit typing must not give
                # it a value type.
                continue
            if vname in _defined_procs:
                # This unit DEFINES a procedure of this name (a statement
                # function, or a CONTAINS child).  It is not a variable, and
                # minting one shadows the definition — ``f2c_i4 and_ = {0};``
                # against the emitter's ``auto and_ = [&](...)`` is
                # 'redefinition of and_'.
                continue
            if vname in unit_external:
                # A per-unit EXTERNAL declaration names a procedure, not a
                # variable — never implicitly type it (nor warn W001) here.
                # The name is resolved via the global EXTERNAL symbol / ABI
                # procedure path; minting a unit-local variable symbol (or a
                # misleading "implicitly typed" warning) would shadow it.
                continue
            if intrinsic_module_entity(vname):
                # An intrinsic-module entity (ISO_C_BINDING C_INT, ...) is
                # neither a variable nor a procedure — it is a named constant
                # / kind selector resolved from the intrinsic tables.  Minting
                # an implicit local for it (e.g. ``f2c_real c_long``) would
                # shadow the real entity and pollute the generated body.
                continue
            if vname in cray_ptr_names:
                # Cray pointer: stores an address, always INTEGER*8.
                unit_types[vname] = CppFundamentalType(int_type_name(8), 8)
                continue
            first_letter = vname[0] if vname else 'i'
            fort_type = rules.get(first_letter, ("REAL", 0))
            unit_types[vname] = self._fort_str_to_cpp(fort_type, flags)
            _ft_disp = (f"{fort_type[0]}*{fort_type[1]}"
                        if isinstance(fort_type, (tuple, list))
                        and len(fort_type) > 1 and fort_type[1]
                        else (fort_type[0] if isinstance(fort_type,
                                                          (tuple, list))
                              else fort_type))
            self._dc.emit(Diagnostic.warning(
                "W001",
                f"Implicitly typed variable '{vname}' as {_ft_disp}",
                first_locs.get(vname) or SourceLocation(file=hu.source_file),
            ).add_note(
                f"implicit rule for '{first_letter}': {_ft_disp} "
                f"(IMPLICIT/IMPLICIT NONE absent)"))
        return unit_types

    def _type_implicit_params(self, hu: HirUnit,
                              unit_types: Dict[str, CppType],
                              rules: Dict[str, Tuple[str, int]],
                              flags: TypeMappingFlags) -> None:
        """Type undeclared params (ParamTypeResolutionPass reads them)."""
        for _p in hu.params:
            if _p.name and not _p.is_alternate_return:
                _pname = _p.name.lower()
                if _pname not in unit_types:
                    _first = _pname[0] if _pname else 'i'
                    _ft = rules.get(_first, ("REAL", 0))
                    unit_types[_pname] = self._fort_str_to_cpp(_ft, flags)

    def _type_func_call_names(self, func_call_names: Set[str],
                              rules: Dict[str, Tuple[str, int]],
                              flags: TypeMappingFlags) -> Dict[str, CppType]:
        """Implicit return types for function-call target names (Step 6)."""
        func_types: Dict[str, CppType] = {}
        for fname in sorted(func_call_names):
            first_letter = fname[0] if fname else 'i'
            fort_type = rules.get(first_letter, ("REAL", 0))
            func_types[fname] = self._fort_str_to_cpp(fort_type, flags)
        return func_types

    @staticmethod
    def _record_loc(first_locs: Dict[str, SourceLocation], name: str,
                    stmt: Optional[HirStmt] = None) -> None:
        """Record the first reference location for *name* (if not already set)."""
        if not name or first_locs is None:
            return
        low = name.lower()
        if low in first_locs:
            return
        loc = getattr(stmt, 'source_loc', None) if stmt is not None else None
        if loc is not None and loc.line:
            first_locs[low] = loc

    @staticmethod
    def _assigned_names_in_body(body: list) -> Set[str]:
        """Names THIS unit's own body ASSIGNS (a plain ``=`` target).

        An implicitly typed name the host uses is host associated into a
        child that only READS it, and is the child's own local once the child
        writes it (measured on gfortran 15.2, both directions).  The
        assignment target is the whole question, so this collects exactly
        that: a bare variable on the left of an assignment, plus the DO
        variable and an ALLOCATE/DEALLOCATE object, which define their name
        the same way for this purpose.
        """
        from src.hir.nodes import HirAssignment, HirDoLoop, HirVariable
        out: Set[str] = set()

        def _bare(e: Any) -> None:
            if isinstance(e, HirVariable) and e.name:
                out.add(e.name.lower())

        def _walk(stmts: Any) -> None:
            for st in stmts or []:
                if isinstance(st, HirAssignment):
                    _bare(st.target)
                elif isinstance(st, HirDoLoop) and st.var_name:
                    out.add(str(st.var_name).lower())
                for attr in ('body', 'then_body', 'else_body', 'elseif_body'):
                    _walk(getattr(st, attr, None))

        _walk(body)
        return out

    @staticmethod
    def _collect_var_refs_from_body(body: list, result: Set[str],
                                      func_names: Optional[Set[str]] = None,
                                      first_locs: Optional[Dict[str, SourceLocation]] = None) -> None:
        """Recursively collect variable name references from HIR body."""
        if func_names is None:
            func_names = set()
        if first_locs is None:
            first_locs = {}
        for stmt in body:
            if not isinstance(stmt, HirStmt):
                continue
            if isinstance(stmt, (HirDoLoop, HirIf, HirArithmeticIf,
                                 HirSelectCase, HirWhere, HirForall)):
                ImplicitResolverPass._collect_compound_refs(
                    stmt, result, func_names, first_locs)
            elif isinstance(stmt, HirEquivStmt):
                ImplicitResolverPass._collect_equiv_member_refs(
                    stmt, result, first_locs)
            elif isinstance(stmt, HirIoStmt):
                ImplicitResolverPass._collect_io_specifier_refs(
                    stmt, result, func_names, first_locs)
            elif isinstance(stmt, HirDeclaration):
                # A declaration's expressions are TYPE-SPEC parts, not
                # variable references: ``CHARACTER(1*BYTE)`` has ``BYTE`` in
                # ``length_expr``, and it names a KIND SELECTOR, not a
                # variable.  ``_collect_declared_names`` already handles the
                # symbols this statement declares; its type-spec contributes
                # nothing to ``all_refs``.
                #
                # The round-24 catch-all in ``_collect_stmt_leaf_refs`` walks
                # every expression position, which includes ``length_expr``,
                # so without this arm a declaration like the above minted an
                # implicit variable for the selector and warned
                # ``W001 Implicitly typed variable 'byte' as REAL`` — 22 new
                # warnings across MYSTRAN, 0 at 7f2d0d85, with a
                # byte-identical .cpp (the selector never reaches codegen).
                ImplicitResolverPass._collect_decl_type_spec_refs(
                    stmt, result, func_names, first_locs)
            else:
                ImplicitResolverPass._collect_stmt_leaf_refs(
                    stmt, result, func_names, first_locs)

    @staticmethod
    def _collect_decl_type_spec_refs(stmt: HirDeclaration, result: Set[str],
                                     func_names: Set[str],
                                     first_locs: Dict[str, SourceLocation]) -> None:
        """Collect the names a declaration's TYPE-SPEC legitimately references.

        Only the bound EXPRESSIONS of an explicit shape are variable
        references (``CHARACTER(LEN=N)``, ``REAL :: A(1:N)``): those name
        variables and must be typed.  A kind selector (``1*BYTE``) is not —
        it is resolved as a constant by kind resolution, and minting an
        implicit variable for it is wrong (and warns).

        ``length_expr``/``kind_name`` are therefore deliberately NOT walked;
        ``length_inquiry`` (``LEN(X)``) keeps its own arm because ``X`` IS a
        variable reference.

        A declared entity's INITIALIZER is likewise a reference position —
        it is not part of the type-spec — and is walked for the same reason
        ``HirAssignment.value`` is: ``REAL :: A(2) = (/ (i, i = 1, 2) /)``
        spells ``i`` nowhere else, and an implied-DO control variable is a
        variable of the scoping unit (F2018 7.4.4.1.6), implicitly typed
        when not declared.  Leaving it unwalked made the name resolve to no
        symbol at all (H007) and the whole unit produced no .cpp
        (gfortran.dg/array_constructor_16.f90:
        ``INTEGER, PARAMETER :: jmin(1:10) = (/ (i, i = 1, 10) /)``).
        """
        for _attr in ('length_inquiry',):
            _e = getattr(stmt, _attr, None)
            if _e is not None:
                ImplicitResolverPass._collect_from_expr(
                    _e, result, func_names, first_locs, stmt)
        for _sym in (getattr(stmt, 'variables', None) or []):
            _init = getattr(_sym, 'init_value', None)
            if _init is not None:
                ImplicitResolverPass._collect_from_expr(
                    _init, result, func_names, first_locs, stmt)
            for _d in (getattr(_sym, 'dimensions', None) or []):
                for _e in (getattr(_d, 'lower_expr', None),
                           getattr(_d, 'upper_expr', None)):
                    if _e is not None:
                        ImplicitResolverPass._collect_from_expr(
                            _e, result, func_names, first_locs, stmt)
                ImplicitResolverPass._collect_extent_names(
                    getattr(_d, 'dim_expr', '') or '', result)

    @staticmethod
    def _collect_extent_names(raw: str, result: Set[str]) -> None:
        """Collect the variable names a SYMBOLIC dimension bound references.

        An explicit-shape bound that is not a literal is carried as the raw
        expression text (``HirDim.dim_expr``: ``n``, ``n*m``, ``size(a)``),
        and every name in it is a reference position — a variable of the
        scoping unit, implicitly typed when the unit declares none (F2018
        7.4.4.1.6 applies to names in specification expressions).  Not
        collecting them left the bound naming a variable no unit declares:
        ``REAL A(N)`` in one ENTRY of a subroutine whose ``N`` is the other
        ENTRY's dummy emitted ``f2c::array<f2c_r4> a({n})`` with no ``n``
        anywhere (measured: gap_dg_entry_array_specs_2).

        A token followed by ``(`` is a CALL designator, not a variable, and
        an intrinsic name is not an entity of this scope at all — neither is
        collected.
        """
        from src.intrinsics import INTRINSIC_NAMES
        for _m in _EXTENT_IDENT_RE.finditer(raw or ""):
            _after = (raw or "")[_m.end():].lstrip()
            if _after.startswith("("):
                continue
            _name = _m.group(0).lower()
            if _name.upper() in INTRINSIC_NAMES:
                continue
            result.add(_name)

    @staticmethod
    def _collect_stmt_leaf_refs(stmt: HirStmt, result: Set[str],
                                func_names: Set[str],
                                first_locs: Dict[str, SourceLocation]) -> None:
        """Collect refs from simple leaf statements (assign/call/data/etc.)."""
        if isinstance(stmt, HirAssignment):
            ImplicitResolverPass._collect_from_expr(
                stmt.target, result, func_names, first_locs, stmt)
            ImplicitResolverPass._collect_from_expr(
                stmt.value, result, func_names, first_locs, stmt)
        elif isinstance(stmt, HirCall):
            for arg in stmt.args:
                ImplicitResolverPass._collect_from_expr(
                    getattr(arg, 'expr', None), result, func_names,
                    first_locs, stmt)
        elif isinstance(stmt, HirFunctionCall):
            if not stmt.is_intrinsic and stmt.name:
                result.add(stmt.name.lower())
                func_names.add(stmt.name.lower())
                ImplicitResolverPass._record_loc(first_locs, stmt.name, stmt)
            for arg in stmt.args:
                ImplicitResolverPass._collect_from_expr(
                    getattr(arg, 'expr', None), result, func_names,
                    first_locs, stmt)
        elif isinstance(stmt, HirDataStmt):
            for pair in stmt.pairs:
                if pair.target:
                    name = pair.target.lower().split('(')[0]
                    result.add(name)
                    ImplicitResolverPass._record_loc(first_locs, name, stmt)
        elif isinstance(stmt, HirAllocate):
            for alloc in stmt.allocations:
                # The allocation OBJECT as a NAME — for the case the HIR
                # carries no structured target (a bare ``ALLOCATE(x)``, whose
                # only trace is ``name``).  A member chain (``ALLOCATE(v%data)``)
                # HAS a target, and its base variable is reached by the
                # ``hir_expr_positions`` sweep below; ``alloc.name`` is then the
                # FLAT ``base%member`` path (parser ``_flatten_alloc_name``),
                # which is not an identifier at all.  Minting a symbol for it
                # declared ``f2c_r4 to%dbl_value = {0};`` — a declaration whose
                # name cannot be written in C++.
                if alloc.name and alloc.target is None:
                    result.add(alloc.name.lower())
                    ImplicitResolverPass._record_loc(first_locs, alloc.name, stmt)
            # R928 SOURCE=/MOLD= operands.  They are statement-level (the
            # alloc-opt-list is a sibling of the allocation list), so the
            # ``hir_expr_positions`` sweep below does not reach them — a name
            # spelled only inside one would get no implicit type.
            for _opt in (stmt.source, stmt.mold):
                ImplicitResolverPass._collect_from_expr(
                    _opt, result, func_names, first_locs, stmt)
            ImplicitResolverPass._collect_stat_var(stmt, result, first_locs)
        elif isinstance(stmt, HirDeallocate):
            ImplicitResolverPass._collect_stat_var(stmt, result, first_locs)
        elif isinstance(stmt, HirPointerAssignment):
            if stmt.pointer_name:
                result.add(stmt.pointer_name.lower())
                ImplicitResolverPass._record_loc(
                    first_locs, stmt.pointer_name, stmt)
        # EVERY expression position of this leaf statement, through the
        # class-keyed authority.  The arms above name the fields they care
        # about, and a statement with no arm here — or an arm that reads only
        # part of the node — is how a name got dropped entirely: a computed
        # ``GOTO (10,20), KV`` has no arm at all (there is no HirGoto branch),
        # and the ALLOCATE arm reads ``alloc.name`` but never the shape, so
        # ``ALLOCATE(B(NSH))`` lost NSH (round-24 audit, F-2/F-3e; both
        # reproduced as H007 with no .cpp emitted).  Recursing here is
        # idempotent — the sets dedupe — so an arm above may read the same
        # position again without harm.
        for _e in hir_expr_positions(stmt):
            ImplicitResolverPass._collect_from_expr(
                _e, result, func_names, first_locs, stmt)

    @staticmethod
    def _collect_compound_refs(stmt: HirStmt, result: Set[str],
                               func_names: Set[str],
                               first_locs: Dict[str, SourceLocation]) -> None:
        """Collect refs from compound statements (DO/IF/SELECT/WHERE/FORALL)."""
        if isinstance(stmt, HirDoLoop) and stmt.var_name:
            result.add(stmt.var_name.lower())
            ImplicitResolverPass._record_loc(first_locs, stmt.var_name, stmt)
        # EVERY expression position of the construct itself, through the
        # class-keyed authority: a DO's bounds AND its ``while_condition``, an
        # IF's condition, a SELECT's selector, a WHERE/FORALL mask.  These
        # were hand-named here, and ``while_condition`` was missing from the
        # list, so ``DO WHILE (n < limit)`` with ``limit`` used nowhere else
        # minted no symbol, failed H007, and the unit emitted no .cpp at all
        # (round-24 audit, F-1; reproduced end to end).
        for _e in hir_expr_positions(stmt):
            ImplicitResolverPass._collect_from_expr(
                _e, result, func_names, first_locs, stmt)
        ImplicitResolverPass._collect_construct_branches(
            stmt, result, func_names, first_locs)

    @staticmethod
    def _collect_construct_branches(node: Any, result: Set[str],
                                    func_names: Set[str],
                                    first_locs: Dict[str, SourceLocation]) -> None:
        """Collect from EVERY branch body of *node*, recursively.

        Which fields hold a branch is the shared authority, not a list of
        favourites: this block used to read only ``cases`` / ``body`` and
        never ``default_body`` / ``elsewhere``, so a name referenced only in
        one of those was dropped and the unit failed H007 with no ``.cpp``
        emitted (round-23 audit, F-1 — reproduced: the identical statement in
        CASE (1) converted, in CASE DEFAULT produced a header and no source).

        The wrapper nodes (``HirCase`` / ``HirElseIf`` / ``HirElsewhere``) are
        NOT subclasses of the construct that owns them, and each carries its
        own selector/mask/condition expression beside the body — that
        expression is collected here too, or a name used only in a CASE
        selector or an ELSE IF condition would be the same hole one level down.
        """
        for attr in CONSTRUCT_BODY_ATTRS:
            block = getattr(node, attr, None)
            if block is None:
                continue
            if not isinstance(block, list):
                block = [block]
            for child in block:
                if isinstance(child, HirCase):
                    for sel in getattr(child, 'selectors', []) or []:
                        ImplicitResolverPass._collect_from_expr(
                            sel.low, result, func_names, first_locs, child)
                        ImplicitResolverPass._collect_from_expr(
                            sel.high, result, func_names, first_locs, child)
                    ImplicitResolverPass._collect_var_refs_from_body(
                        child.body, result, func_names, first_locs)
                elif isinstance(child, HirElseIf):
                    ImplicitResolverPass._collect_from_expr(
                        child.condition, result, func_names, first_locs, child)
                    ImplicitResolverPass._collect_var_refs_from_body(
                        child.body, result, func_names, first_locs)
                elif isinstance(child, HirElsewhere):
                    ImplicitResolverPass._collect_from_expr(
                        child.mask, result, func_names, first_locs, child)
                    ImplicitResolverPass._collect_var_refs_from_body(
                        child.body, result, func_names, first_locs)
                elif isinstance(child, HirStmt):
                    # A real statement (or a nested construct): the body walk
                    # routes it through _collect_compound_refs again.
                    ImplicitResolverPass._collect_var_refs_from_body(
                        [child], result, func_names, first_locs)
                else:
                    # An expression-valued body field (HirImpliedDo.body).
                    ImplicitResolverPass._collect_from_expr(
                        child, result, func_names, first_locs, node)

    @staticmethod
    def _collect_equiv_member_refs(stmt: HirEquivStmt, result: Set[str],
                                   first_locs: Dict[str, SourceLocation]) -> None:
        """Collect EQUIVALENCE member names (subject to implicit typing).

        Per the Fortran standard, a member that is not explicitly declared is
        subject to implicit typing (the EQUIVALENCE statement references the
        name).  Collect every member of every group so implicit symbols exist
        for them — a member never referenced in executable statements (e.g.
        the primary of a pure-local EQUIVALENCE) would otherwise have no
        symbol at all.
        """
        for _grp in stmt.groups:
            for _mem in _grp:
                _mn = getattr(_mem, 'name', '')
                if _mn:
                    result.add(_mn.lower())
                    ImplicitResolverPass._record_loc(first_locs, _mn.lower(), stmt)

    @staticmethod
    def _collect_io_specifier_refs(stmt: HirIoStmt, result: Set[str],
                                   func_names: Set[str],
                                   first_locs: Dict[str, SourceLocation]) -> None:
        """Collect I/O specifier variables (IOSTAT=, ERR=, INQUIRE targets)."""
        from src.io_specifiers import INQUIRE_RESULT_VARS
        for item in stmt.io_list:
            ImplicitResolverPass._collect_from_expr(
                item, result, func_names, first_locs, stmt)
        # Iterate the AUTHORITY, not a local copy: this list used to name 12
        # of the specifiers by hand and silently missed the other 11, so a
        # variable assigned by e.g. ``INQUIRE(..., ACCESS=ACC)`` was never
        # registered here (round-27 finding 1 — reachable only because
        # SymbolCollectorPass keeps the full IMPLICIT rules as a fallback,
        # which is why the consequence was never observed).  Reading the
        # authority means a specifier added to IoStatement is picked up with
        # no edit, and tests/unit/test_io_specifier_authority.py fails if
        # anyone reintroduces a hand-list.
        for _spec_attr in sorted(INQUIRE_RESULT_VARS):
            _sv = getattr(stmt, _spec_attr, None)
            if isinstance(_sv, str) and _sv:
                result.add(_sv.lower().split('(')[0])
                ImplicitResolverPass._record_loc(first_locs, _sv, stmt)
            elif _sv is not None:
                ImplicitResolverPass._collect_from_expr(
                    _sv, result, func_names, first_locs, stmt)

    @staticmethod
    def _collect_stat_var(stmt: Any, result: Set[str],
                          first_locs: Dict[str, SourceLocation]) -> None:
        """Collect the ``STAT=`` variable of ALLOCATE / DEALLOCATE (R928).

        ``stat-variable`` is an ASSIGNMENT TARGET of the statement (F2018
        9.7.1.1: the processor assigns the status to it), so it is a
        variable reference like any other and must be minted here.  The HIR
        carries it as a plain ``str`` name, which is exactly the shape both
        walks above skip: the expression arms read ``HirExpr`` nodes, and
        ``hir_expr_positions`` deliberately ignores ``str`` values (a bare
        record number, an I/O format).  Nothing else in the resolver names
        this field, so an implicitly-typed status variable got no symbol and
        its lowering emitted the bare identifier against no declaration
        (measured: gap_dg_char_array_structure_constructor, whose contained
        ``ALLOCATE (c(n), STAT=IALLOC_FLAG)`` emitted
        ``ialloc_flag = (f2c::alloc_stat_scope(true), c.resize(n));`` and
        the unit failed to compile).

        A DECLARED status variable is untouched: ``_type_undeclared_vars``
        drops every name in ``declared``, and ``_write_unit_implicit_var``
        never shadows a host/module binding.
        """
        if stmt.stat_var:
            result.add(stmt.stat_var.lower())
            ImplicitResolverPass._record_loc(first_locs, stmt.stat_var, stmt)

    @staticmethod
    def _collect_from_expr(expr: Any, result: Set[str],
                           func_names: Optional[Set[str]] = None,
                           first_locs: Optional[Dict[str, SourceLocation]] = None,
                           stmt: Optional[HirStmt] = None) -> None:
        """Recursively collect variable names from a HIR expression tree."""
        if func_names is None:
            func_names = set()
        if first_locs is None:
            first_locs = {}
        if expr is None:
            return
        # The NAME is a VARIABLE reference only for nodes that ARE a variable
        # reference.  ``name`` also exists on HirFunctionCall/HirCall, where it
        # names a PROCEDURE — collecting it here would mint a variable symbol
        # for an intrinsic and shadow its own declaration
        # (``f2c_r4 present_ = {0};`` above ``present_(_p_y)`` ->
        # "'present_' cannot be used as a function").  That is exactly what a
        # blanket ``getattr(expr, 'name', '')`` did; the isinstance chain this
        # replaced had the discrimination and the blanket read lost it.
        if isinstance(expr, (HirVariable, HirArrayRef, HirSubstringRef)):
            if expr.name:
                result.add(expr.name.lower())
                ImplicitResolverPass._record_loc(first_locs, expr.name, stmt)
        elif isinstance(expr, HirFunctionCall) and not expr.is_intrinsic:
            # A procedure reference: it IS a name this unit uses, so record it
            # — whether it needs a *symbol* is decided later, by whether this
            # unit DEFINES a procedure of that name (see _type_undeclared_vars
            # and unit_defined_procs), not by its spelling.
            #
            # It must be recorded unconditionally.  Two failures bracket this
            # line and a NAME-keyed test cannot separate them:
            #
            #   * filtering by ``INTRINSIC_NAMES`` (round 24, 010490b3) stopped
            #     the blank name-read from minting a variable for the intrinsic
            #     PRESENT — ``f2c_r4 present_ = {0};`` shadowing ``present_()``,
            #     36 CPP_BUILD_FAIL.  But ``AND``/``OR`` are intrinsic names
            #     AND the statement functions gap_xfldef defines, so the filter
            #     dropped them too: ``f2c_i4 and_ = {0};`` then collided with
            #     the emitter's ``auto and_ = [&](...)`` — 'redefinition of
            #     and_', 4 CPP_BUILD_FAIL (round-24 regression).
            #   * dropping the filter without the unit-definition check brings
            #     ``present_`` straight back.
            #
            # A name-keyed filter and a name-keyed exempter are the same
            # mistake with opposite signs.  The discriminator below is a
            # definition in this unit, which is a property of the program, not
            # of the name.
            if expr.name:
                result.add(expr.name.lower())
                func_names.add(expr.name.lower())
        # EVERY sub-expression, through the class-keyed authority.  The
        # per-class isinstance chain that used to live here read only
        # ``ArrayRef.indices``, ``BinaryOp.left/right``, ``UnaryOp.operand``,
        # ``FunctionCall.args``, ``MemberAccess.target`` and
        # ``ImpliedDo.body`` — so a name whose only reference was a DO WHILE
        # condition, a computed-GOTO selector, a substring bound, a FORALL
        # index bound, an ALLOCATE shape or a CASE selector got no symbol and
        # the whole unit emitted NO .cpp at all (round-24 audit; each shape
        # reproduced).
        for _child in hir_expr_positions(expr):
            ImplicitResolverPass._collect_from_expr(
                _child, result, func_names, first_locs, stmt)

    @staticmethod
    def _fort_str_to_cpp(fort_type: Any,
                         flags: TypeMappingFlags) -> CppType:
        """Map an implicit rule value (``(type, kind)`` tuple — kind 0 is the
        default width) to its C++ type.

        Pure delegation to ``type_mapping.fortran_rule_to_cpp_type`` — the
        single forward ``(type, kind) → CppType`` authority, shared with
        ParamCollectPass's untyped-PARAMETER path so implicit typing and
        PARAMETER typing can never disagree (audit round 18 F-2).  A
        kind-typed rule (``IMPLICIT REAL*8 (A-H)``) must NOT silently demote
        to the default real width (audit round 9 F2) — the authority threads
        the kind through the type-name/size tables.
        """
        return fortran_rule_to_cpp_type(fort_type, flags)
