"""
Implicit type resolution pass.

Fortran's implicit typing rules (I-N → INTEGER, A-H/O-Z → REAL, ...)
are applied here.  This pass walks all HIR units, collects IMPLICIT
statements, identifies undeclared variables, and assigns explicit
C++ types.  Reads from ``ctx.hir_units`` — no raw AST access.
"""

from __future__ import annotations
from typing import Dict, List, Any, Optional, Set
from dataclasses import dataclass, field

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import Diagnostic, DiagnosticCollector, SourceLocation
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppStringType,
)
from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
from src.ast_nodes import FortranType
from src.abi.mangle import safe_ident
from src.hir.nodes import (
    HirUnitKind, HirDeclaration, HirStmt, HirExpr,
    HirAssignment, HirCall, HirFunctionCall, HirDoLoop,
    HirDataStmt, HirIoStmt, HirIf, HirArithmeticIf,
    HirSelectCase, HirWhere, HirForall, HirAllocate,
    HirPointerAssignment, HirEquivStmt, HirVariable, HirBinaryOp,
    HirUnaryOp, HirArrayRef, HirSubstringRef, HirMemberAccess,
    HirImpliedDo, HirLiteral, HirSymbol,
)


_DEFAULT_IMPLICIT: Dict[str, str] = {}
for _c in range(ord('a'), ord('z') + 1):
    _letter = chr(_c)
    if _letter in 'ijklmn':
        _DEFAULT_IMPLICIT[_letter] = "INTEGER"
    else:
        _DEFAULT_IMPLICIT[_letter] = "REAL"


class ImplicitResolverPass(Pass):
    """Resolve implicit types for all Fortran variables.

    Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
    """

    name = "implicit-resolver"
    description = "Apply Fortran implicit typing rules (I-N→INTEGER, etc.)"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "hir_units", "_cray_pointer_map"}
    produces: Set[str] = {"implicit_types", "global_symbols"}

    def __init__(self):
        self._dc = DiagnosticCollector()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        flags = TypeMappingFlags(
            int_width=ctx.int_width,
            real_width=ctx.real_width,
            name_suffix=ctx.name_suffix,
            compiler=ctx.fortran_compiler,
        )

        # Cray pointer variables always hold addresses → INTEGER (f2c_i8),
        # regardless of the implicit I-N rule (e.g. a pointer named
        # dynworkoff0ptr must NOT become REAL because it starts with 'D').
        cray_ptr_names = set()
        for ptr_name in (ctx._cray_pointer_map or {}).values():
            if ptr_name:
                cray_ptr_names.add(ptr_name.lower())
        # Also collect from pointee symbols (CrayPointerResolverPass marks them)
        for _sym in (ctx.global_symbols or {}).values():
            _cpn = getattr(_sym, 'cray_pointer_name', None)
            if _cpn:
                cray_ptr_names.add(_cpn.lower())

        implicit_types: Dict[tuple, Dict[str, CppType]] = {}
        # Implicit types for function-call target names (separate from
        # implicit VARIABLES: a function-call name is a procedure, so its type
        # must not feed build_implicit_decls and become a local variable decl).
        func_call_types: Dict[tuple, Dict[str, CppType]] = {}
        h_units = ctx.hir_units or []

        # Per-unit EXTERNAL declarations — ``_resolve_hir_unit`` collects them
        # alongside the implicit types (see the write-back loop below).
        external_names_by_unit: Dict[tuple, Set[str]] = {}
        for hu in h_units:
            self._resolve_hir_unit(hu, implicit_types, func_call_types, flags,
                                   cray_ptr_names, external_names_by_unit)

        ctx.implicit_types = implicit_types

        # ── Write implicit types into ctx.global_symbols (per unit scope) ──
        gs = ctx.global_symbols
        for (file_id, uname), var_types in implicit_types.items():
            gs.set_current_unit(uname)
            unit_external = external_names_by_unit.get((file_id, uname), set())
            for vname, cpp_type in var_types.items():
                # Resolve against THIS unit's scope only.  A bare ``lookup()``
                # would fall back to the global scope and let a same-named
                # global symbol (a procedure, a COMMON member, another unit's
                # entity) absorb this unit's implicit type — and conversely
                # leave no unit-scope symbol for this implicit variable.  An
                # implicit variable is private to its program unit: it must get
                # its own unit-scope symbol.
                sym = gs.lookup_current(vname)
                if sym is None:
                    # A global entity (module variable, cross-unit storage) that
                    # is NOT a procedure must NOT be shadowed by a unit-local
                    # implicit symbol — the unit sees it through USE / host
                    # association.  Only procedures (a same-named SUBROUTINE
                    # elsewhere) must not absorb the implicit type: an implicit
                    # variable is private to its program unit.
                    glob = gs.lookup_global(vname)
                    if glob is not None and not glob.is_common and not gs.is_procedure(vname):
                        if glob.cpp_type is None:
                            glob.cpp_type = cpp_type
                        continue
                    # An EXTERNAL-declared name is a procedure (function
                    # pointer) in the unit that declares it — never an
                    # implicit variable there.  Implicit typing applies to
                    # variables only; minting a unit-scope variable for it
                    # would shadow the unit's EXTERNAL procedure symbol and
                    # break call-argument ABI classification (a procedure
                    # actual argument must lower to a function pointer, not
                    # a scalar address).
                    #
                    # EXTERNAL is a per-unit declaration (flang R802
                    # attr-spec): the global-scope is_external flag
                    # aggregates every unit's declarations and is NOT the
                    # authority for THIS unit.  A same-named EXTERNAL in a
                    # sibling unit does not make the name a procedure here —
                    # an implicit variable is private to its program unit
                    # and must still get its own unit-scope symbol (e.g.
                    # implicit INTEGER SWITCH in PROG vs EXTERNAL SWITCH in
                    # a sibling SUBROUTINE).  The unit's own EXTERNAL
                    # declaration is the semantic authority.
                    if vname in unit_external:
                        continue
                    sym = HirSymbol(
                        name=vname, cpp_name=safe_ident(vname),
                        cpp_type=cpp_type,
                        used_as_variable=True,
                    )
                    gs[vname] = sym
                elif sym.cpp_type is None:
                    sym.cpp_type = cpp_type

        # ── Write implicit function-call return types into global_symbols ──
        # Functions defined in the conversion already get their return type
        # from their own definition (see below); only external call targets
        # need the calling unit's implicit typing, which ForwardDeclPass reads
        # back via ``sym.cpp_type``.
        for (file_id, uname), f_types in func_call_types.items():
            gs.set_current_unit(uname)
            for fname, cpp_type in f_types.items():
                if gs.is_function(fname):
                    continue
                sym = gs.lookup(fname)
                if sym is None:
                    sym = HirSymbol(
                        name=fname, cpp_name=safe_ident(fname),
                        cpp_type=cpp_type,
                    )
                    gs[fname] = sym
                elif sym.cpp_type is None:
                    sym.cpp_type = cpp_type
        gs.set_current_unit(None)

        # ── Resolve function return types using IMPLICIT rules ──
        for hu in h_units:
            if hu.kind.name != 'FUNCTION' or hu.return_type is not None or not hu.name:
                continue
            key = (hu.file_id, hu.name.lower())
            rules = _DEFAULT_IMPLICIT
            first = hu.name[0].lower()
            ft = rules.get(first, "REAL")
            if ft == "INTEGER":
                hu.return_type = CppFundamentalType("f2c_integer", flags.int_width)
            elif ft == "REAL":
                hu.return_type = CppFundamentalType("f2c_real", flags.real_width)
            elif ft == "COMPLEX":
                # Bare COMPLEX follows the real width: f2c_dcomplex under -r8,
                # f2c_complex otherwise (delegates to the single type-mapping
                # source of truth in src/type_mapping.py).
                hu.return_type = fortran_to_cpp_type(FortranType.from_decl("COMPLEX", 0, 0), flags)
            elif ft in ("DOUBLE PRECISION", "DOUBLE"):
                hu.return_type = CppFundamentalType("f2c_double", 8)
            elif ft == "LOGICAL":
                hu.return_type = CppFundamentalType("f2c_logical", flags.int_width)
            elif ft.startswith("CHARACTER"):
                hu.return_type = CppStringType(length=1)
            else:
                hu.return_type = CppFundamentalType("f2c_real", flags.real_width)

        return PassResult.success(input_data, diagnostics=self._dc)

    def _resolve_hir_unit(self, hu,
                           result: Dict[tuple, Dict[str, CppType]],
                           func_result: Dict[tuple, Dict[str, CppType]],
                           flags: TypeMappingFlags,
                           cray_ptr_names: set = None,
                           external_result: Dict[tuple, Set[str]] = None):
        """Resolve implicit types for a single HIR unit."""
        key = (hu.file_id, hu.name.lower())
        if cray_ptr_names is None:
            cray_ptr_names = set()
        if external_result is None:
            external_result = {}

        # Step 1: Collect IMPLICIT rules from HIR declarations
        rules = dict(_DEFAULT_IMPLICIT)
        is_implicit_none = False
        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if stmt.var_type == "IMPLICIT":
                ir = stmt.implicit_rules
                if isinstance(ir, (list, dict)) and len(ir) == 0:
                    is_implicit_none = True
                    rules = {}
                elif isinstance(ir, dict) and ir:
                    rules.update(ir)


        if is_implicit_none:
            result[key] = {}
            func_result[key] = {}
            external_result[key] = set()
            for child in getattr(hu, 'contains', []):
                self._resolve_hir_unit(child, result, func_result, flags,
                                       cray_ptr_names, external_result)
            return

        # Step 2: Collect explicitly declared variable names from HIR
        declared: Set[str] = set()
        # EXTERNAL names declared by THIS unit (per-unit procedure
        # declarations — see the EXTERNAL branch below).
        unit_external: Set[str] = set()
        for p in hu.params:
            if p.name and not p.is_alternate_return:
                declared.add(p.name.lower())
        # Also add the function name itself (it can be used as return variable)
        if hu.name:
            declared.add(hu.name.lower())

        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration):
                continue
            # EXTERNAL is a per-unit declaration: record the names THIS unit
            # declares as external procedures.  They are meta (not typed
            # variables) and stay out of ``declared``; the write-back loop
            # in ``run()`` consults this set instead of the global-scope
            # is_external flag (which aggregates all units' declarations).
            if stmt.var_type == "EXTERNAL":
                for sym in stmt.variables:
                    if sym.name:
                        unit_external.add(sym.name.lower())
                continue
            # Meta statements: COMMON members are still typed variables
            # (implicit typing applies to them), every other meta keyword
            # (PARAMETER/IMPLICIT/SAVE/DIMENSION/EXTERNAL/NAMELIST) is not
            # a declaration of a typed variable — skip via is_meta.
            if stmt.var_type == "COMMON":
                for sym in stmt.variables:
                    if sym.name:
                        declared.add(sym.name.lower())
            elif not stmt.is_meta:
                for sym in stmt.variables:
                    if sym.name:
                        declared.add(sym.name.lower())

        # Step 3: Collect all variable references in HIR body
        all_refs: Set[str] = set()
        # First reference location per name (from HIR statement source_loc).
        first_locs: Dict[str, SourceLocation] = {}
        # Function-call target names — subject to implicit typing even when the
        # name is EXTERNAL-declared (EXTERNAL states the name is a procedure,
        # it does NOT type it; e.g. IMPLICIT INTEGER (A-Z) → integer function).
        func_call_names: Set[str] = set()
        self._collect_var_refs_from_body(hu.body, all_refs, func_call_names,
                                         first_locs)

        # Step 4: Compute implicit types for undeclared variables.
        # Function-call names are procedures, not variables — they are typed
        # in Step 6 instead, so they must not become local-variable types.
        unit_types: Dict[str, CppType] = {}
        for vname in sorted(all_refs):
            if vname in declared or vname in func_call_names:
                continue
            if vname in cray_ptr_names:
                # Cray pointer variable: stores an address, always INTEGER*8.
                unit_types[vname] = CppFundamentalType("f2c_i8", 8)
                continue
            first_letter = vname[0] if vname else 'i'
            fort_type = rules.get(first_letter, "REAL")
            cpp_type = self._fort_str_to_cpp(fort_type, flags)
            unit_types[vname] = cpp_type
            # Attach a NOTE pointing at the implicit-typing rule (first
            # letter) that produced the type, so the warning is actionable.
            self._dc.emit(Diagnostic.warning(
                "W001",
                f"Implicitly typed variable '{vname}' as {fort_type}",
                first_locs.get(vname) or SourceLocation(file=hu.source_file),
            ).add_note(
                f"implicit rule for '{first_letter}': {fort_type} "
                f"(IMPLICIT/IMPLICIT NONE absent)"))

        # Step 5: Compute implicit types for params (needed by
        # ParamTypeResolutionPass step 6, which reads unit_types for
        # params whose global_symbols entry is contaminated by another
        # unit's same-named variable).
        for _p in hu.params:
            if _p.name and not _p.is_alternate_return:
                _pname = _p.name.lower()
                if _pname not in unit_types:
                    _first = _pname[0] if _pname else 'i'
                    _ft = rules.get(_first, "REAL")
                    unit_types[_pname] = self._fort_str_to_cpp(_ft, flags)

        # Step 6: Implicit return types for function-call target names.
        # A function-call name is a procedure, not a variable: it must NOT be
        # stored in ``implicit_types`` (that map drives local CppVarDecls), so
        # it is collected separately and typed against this unit's rules here.
        # Explicitly typed functions (e.g. ``INTEGER FUNKY``) already carry a
        # cpp_type and are protected by the None-guard in ``run()``.
        func_types: Dict[str, CppType] = {}
        for fname in sorted(func_call_names):
            first_letter = fname[0] if fname else 'i'
            fort_type = rules.get(first_letter, "REAL")
            func_types[fname] = self._fort_str_to_cpp(fort_type, flags)

        result[key] = unit_types
        func_result[key] = func_types
        external_result[key] = unit_external

        for child in getattr(hu, 'contains', []):
            self._resolve_hir_unit(child, result, func_result, flags,
                                   cray_ptr_names, external_result)

    @staticmethod
    def _record_loc(first_locs: Dict[str, SourceLocation], name: str,
                    stmt=None) -> None:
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
    def _collect_var_refs_from_body(body: list, result: Set[str],
                                    func_names: Set[str] = None,
                                    first_locs: Dict[str, SourceLocation] = None):
        """Recursively collect variable name references from HIR body."""
        if func_names is None:
            func_names = set()
        if first_locs is None:
            first_locs = {}
        for stmt in body:
            if not isinstance(stmt, HirStmt):
                continue

            # Direct variable name extraction
            if isinstance(stmt, HirAssignment):
                ImplicitResolverPass._collect_from_expr(stmt.target, result, func_names, first_locs, stmt)
                ImplicitResolverPass._collect_from_expr(stmt.value, result, func_names, first_locs, stmt)

            elif isinstance(stmt, HirCall):
                for arg in stmt.args:
                    ImplicitResolverPass._collect_from_expr(getattr(arg, 'expr', None), result, func_names, first_locs, stmt)

            elif isinstance(stmt, HirFunctionCall):
                if not stmt.is_intrinsic and stmt.name:
                    result.add(stmt.name.lower())
                    func_names.add(stmt.name.lower())
                    ImplicitResolverPass._record_loc(first_locs, stmt.name, stmt)
                for arg in stmt.args:
                    ImplicitResolverPass._collect_from_expr(getattr(arg, 'expr', None), result, func_names, first_locs, stmt)

            elif isinstance(stmt, HirDoLoop):
                if stmt.var_name:
                    result.add(stmt.var_name.lower())
                    ImplicitResolverPass._record_loc(first_locs, stmt.var_name, stmt)
                ImplicitResolverPass._collect_from_expr(stmt.start, result, func_names, first_locs, stmt)
                ImplicitResolverPass._collect_from_expr(stmt.end, result, func_names, first_locs, stmt)
                ImplicitResolverPass._collect_from_expr(stmt.step, result, func_names, first_locs, stmt)
                ImplicitResolverPass._collect_var_refs_from_body(stmt.body, result, func_names, first_locs)

            elif isinstance(stmt, HirIf):
                ImplicitResolverPass._collect_from_expr(stmt.condition, result, func_names, first_locs, stmt)
                ImplicitResolverPass._collect_var_refs_from_body(stmt.then_body, result, func_names, first_locs)
                ImplicitResolverPass._collect_var_refs_from_body(stmt.else_body, result, func_names, first_locs)

            elif isinstance(stmt, HirArithmeticIf):
                ImplicitResolverPass._collect_from_expr(stmt.condition, result, func_names, first_locs, stmt)

            elif isinstance(stmt, HirSelectCase):
                ImplicitResolverPass._collect_from_expr(getattr(stmt, 'expression', None), result, func_names, first_locs, stmt)
                for case in stmt.cases:
                    ImplicitResolverPass._collect_var_refs_from_body(case.body, result, func_names, first_locs)

            elif isinstance(stmt, (HirWhere, HirForall)):
                ImplicitResolverPass._collect_var_refs_from_body(stmt.body, result, func_names, first_locs)

            elif isinstance(stmt, HirDataStmt):
                for pair in stmt.pairs:
                    if pair.target:
                        name = pair.target.lower().split('(')[0]
                        result.add(name)
                        ImplicitResolverPass._record_loc(first_locs, name, stmt)

            elif isinstance(stmt, HirEquivStmt):
                # EQUIVALENCE members are variables: per the Fortran
                # standard, a member that is not explicitly declared is
                # subject to implicit typing (the EQUIVALENCE statement
                # itself references the name).  Collect every member of
                # every group so implicit symbols exist for them — a
                # member never referenced in executable statements (e.g.
                # the primary of a pure-local EQUIVALENCE like
                # EQUIVALENCE (NZZ,BUF1) with only BUF1 used in the
                # body) would otherwise have no symbol at all, and an
                # ENTRY function sharing this unit's EQUIVALENCE storage
                # could not declare/alias against it.
                for _grp in stmt.groups:
                    for _mem in _grp:
                        _mn = getattr(_mem, 'name', '')
                        if _mn:
                            result.add(_mn.lower())
                            ImplicitResolverPass._record_loc(first_locs, _mn.lower(), stmt)

            elif isinstance(stmt, HirIoStmt):
                for item in stmt.io_list:
                    ImplicitResolverPass._collect_from_expr(item, result, func_names, first_locs, stmt)
                # I/O specifier variables (IOSTAT=, ERR=, END=, INQUIRE
                # EXIST/OPENED/... targets) are implicit variables too —
                # e.g. WRITE(..., IOSTAT=IERR) with no other use of IERR.
                for _spec_attr in ('iostat_var', 'exist_var', 'opened_var',
                                   'named_var', 'number_var', 'recl_var',
                                   'nextrec_var', 'name_var', 'sequential_var',
                                   'pos_var', 'size_var', 'iolength_expr'):
                    _sv = getattr(stmt, _spec_attr, None)
                    if isinstance(_sv, str) and _sv:
                        result.add(_sv.lower().split('(')[0])
                        ImplicitResolverPass._record_loc(first_locs, _sv, stmt)
                    elif _sv is not None:
                        ImplicitResolverPass._collect_from_expr(
                            _sv, result, func_names, first_locs, stmt)

            elif isinstance(stmt, HirAllocate):
                for alloc in stmt.allocations:
                    if alloc.name:
                        result.add(alloc.name.lower())
                        ImplicitResolverPass._record_loc(first_locs, alloc.name, stmt)

            elif isinstance(stmt, HirPointerAssignment):
                if stmt.pointer_name:
                    result.add(stmt.pointer_name.lower())
                    ImplicitResolverPass._record_loc(first_locs, stmt.pointer_name, stmt)

    @staticmethod
    def _collect_from_expr(expr, result: Set[str], func_names: Set[str] = None,
                           first_locs: Dict[str, SourceLocation] = None,
                           stmt=None):
        """Recursively collect variable names from a HIR expression tree."""
        if func_names is None:
            func_names = set()
        if first_locs is None:
            first_locs = {}
        if expr is None:
            return
        if isinstance(expr, HirVariable):
            if expr.name:
                result.add(expr.name.lower())
                ImplicitResolverPass._record_loc(first_locs, expr.name, stmt)
        elif isinstance(expr, HirArrayRef):
            if expr.name:
                result.add(expr.name.lower())
                ImplicitResolverPass._record_loc(first_locs, expr.name, stmt)
            for idx in expr.indices:
                ImplicitResolverPass._collect_from_expr(idx, result, func_names, first_locs, stmt)
        elif isinstance(expr, HirSubstringRef):
            if expr.name:
                result.add(expr.name.lower())
                ImplicitResolverPass._record_loc(first_locs, expr.name, stmt)
        elif isinstance(expr, HirBinaryOp):
            ImplicitResolverPass._collect_from_expr(expr.left, result, func_names, first_locs, stmt)
            ImplicitResolverPass._collect_from_expr(expr.right, result, func_names, first_locs, stmt)
        elif isinstance(expr, HirUnaryOp):
            ImplicitResolverPass._collect_from_expr(expr.operand, result, func_names, first_locs, stmt)
        elif isinstance(expr, HirFunctionCall):
            if not expr.is_intrinsic and expr.name:
                result.add(expr.name.lower())
                func_names.add(expr.name.lower())
                ImplicitResolverPass._record_loc(first_locs, expr.name, stmt)
            for arg in expr.args:
                ImplicitResolverPass._collect_from_expr(getattr(arg, 'expr', None), result, func_names, first_locs, stmt)
        elif isinstance(expr, HirMemberAccess):
            ImplicitResolverPass._collect_from_expr(expr.target, result, func_names, first_locs, stmt)
        elif isinstance(expr, HirImpliedDo):
            for item in expr.body:
                ImplicitResolverPass._collect_from_expr(item, result, func_names, first_locs, stmt)

    @staticmethod
    def _fort_str_to_cpp(fort_type: str, flags: TypeMappingFlags) -> CppType:
        if fort_type == "INTEGER":
            return CppFundamentalType("f2c_integer", flags.int_width)
        if fort_type == "REAL":
            return CppFundamentalType("f2c_real", flags.real_width)
        if fort_type in ("DOUBLE PRECISION", "DOUBLE"):
            return CppFundamentalType("f2c_double", 8)
        if fort_type == "COMPLEX":
            # Bare COMPLEX follows the real width: f2c_dcomplex under -r8,
            # f2c_complex otherwise (delegates to the single type-mapping
            # source of truth in src/type_mapping.py).
            return fortran_to_cpp_type(FortranType.from_decl("COMPLEX", 0, 0), flags)
        if fort_type == "LOGICAL":
            return CppFundamentalType("f2c_logical", flags.int_width)
        if fort_type == "CHARACTER":
            return CppFundamentalType("char", 1)
        ft = FortranType.from_decl(fort_type, kind=0, length=0)
        return fortran_to_cpp_type(ft, flags)
