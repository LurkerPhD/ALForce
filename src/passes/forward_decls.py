"""
Forward declaration resolution pass.

Pre-computes forward declarations for EXTERNAL functions and cross-file
call targets BEFORE lowering, so LowerToCppIRPass doesn't need to query
global_symbols, implicit_types, or assumed_char_params for signature generation.

Writes ctx._external_fwd_decls: Dict[str, List[Tuple[str, str]]]
  Key: normalized source_path
  Value: list of ``(decl, name)`` — the "ret_type F2C_ABI_PROC(name)
  (void*, ...);" string plus the bare Fortran name it declares, so the
  consumer (LowerToCppIRPass) never needs to regex-parse the rendered text.
"""

from __future__ import annotations
import os
from typing import Any, Callable, Dict, List, Set, Optional, Tuple

from src.symbol_table import ScopedSymbolTable, HirSymbol
from src.passes.infrastructure import Pass, PassContext, PassResult, DefSite
from src.cpp_ir.cpp_types import CppType, is_void_cpp_type, CppStringType
from src.cpp_ir.emitter import emit_abi_fwd_decl
from src.hir.implicit import default_implicit_type_name
from src.hir.nodes import HirUnitKind, HirCall, HirVariable, HirUnit, HirStmt
from src.hir.call_counts import max_call_arg_counts
from src.passes.hir_utils import (collect_func_calls, reached_call_name,
                                  CONSTRUCT_BODY_ATTRS)
from src.abi.calling import needs_hidden_char_len
from src.abi.mangle import derived_type_name
from src.abi.names import (F2C_INTEGER_CTOR, F2C_REAL_CTOR,
                          F2C_INTEGER_NAME, F2C_REAL_NAME)

# Names handled by lowering.call_hir._lower_builtin_runtime() — lowered to
# direct C++ calls (fflush, std::exit, etc.), not to ABI-wrapped extern "C"
# functions.  These are listed in INTRINSIC_NAMES in src/intrinsics.py,
# so they are already excluded from forward declarations at line 103 below.


def _alias_targets_array(gs: ScopedSymbolTable, local: str, orig: str) -> bool:
    """Whether a USE-rename alias denotes an ARRAY VARIABLE, not a procedure.

    A rename binds both procedures and variables, and a module ARRAY is
    call-shaped in the HIR (Fortran's ``name(expr)`` ambiguity: ast_to_hir
    models an element reference as a HirFunctionCall when the array is not
    visible to it).  Emitting a function declaration for such a name collides
    with the variable's own extern declaration ("redeclared as different kind
    of entity" — gap_char_ret_module_array_elem_arg_variant).  The symbol table
    is the authority for procedure-vs-array, the same one lowering keys its
    array-as-call branch on.

    Both spellings are probed: a USE-imported entity is registered under its
    ORIGINAL name (``tbl`` is not a symbol at all; ``table`` is, and carries
    is_array=True).
    """
    for name in (local, orig):
        sym = gs.get(name)
        if sym is not None and getattr(sym, 'is_array', False) \
                and not getattr(sym, 'is_procedure', False):
            return True
    return False


class ForwardDeclPass(Pass):
    """Resolve forward declarations for external/cross-file calls.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (side effect: ctx._external_fwd_decls populated)
    """

    name = "forward-decls"
    description = "Pre-compute external/cross-file forward declarations"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "hir_units", "implicit_types",
                          "interface_map", "struct_defs",
                          "module_rename_map", "func_def_file",
                          "array_result_functions", "bind_c_interface_names",
                          "bind_c_interface_params", "bind_c_results", "callee_signatures",
                          "entry_names", "module_proc_map",
                          "module_rename_owner", "external_module_proc_sigs",
                          # A type-bound binding's target is address-taken by
                          # the emitted ``poly_bindings<T>`` table, so the
                          # struct set the lowering emits per file — its own
                          # ``struct_defs`` plus the native modules'
                          # ``external_struct_defs`` — is what says which
                          # targets must be declared here.
                          "external_struct_defs"}
    produces: Set[str] = {"_external_fwd_decls"}

    def _emit_file_fwd_decls(self, source_path: str, file_id_map: Dict[str, str], file_call_targets: Dict[str, Set[str]],
                              call_stmt_targets: Dict[str, Set[str]], external_names: List[str], func_def_file: Dict[str, Set[DefSite]],
                              all_param_names: Set[str], h_unit_names: Set[str], sf_names_by_source: Dict[str, Set[str]],
                              struct_names: Set[str], _resolve_ret: Callable[[str, Optional[HirSymbol]], str], call_arg_counts: Dict[str, int],
                              param_count_by_name: Dict[str, int], result: Dict[str, List[Tuple[str, str]]], gs: ScopedSymbolTable, all_units_lower: Set[str],
                              module_proc_map: Dict[str, str],
                              native_module_sigs: Optional[Dict[str, Any]] = None,
                              bind_c_interface_names: Optional[Dict[str, str]] = None,
                              bind_c_interface_params: Optional[Dict[str, list]] = None,
                              bind_c_results: Optional[Dict[str, str]] = None,
                              alias_owners: Optional[Dict[str, Set[str]]] = None) -> None:
        """Emit fallback forward declarations for one source file.

        *alias_owners* lists, for this file, the call targets reached through a
        USE-rename alias: original name -> the modules it resolves to HERE.
        Each (original, module) pair needs its own declaration — an alias is
        the only thing that tells two same-named module procedures apart, and
        the flat ``module_proc_map`` holds just one of them.
        """
        curr_norm = os.path.normpath(source_path)
        decls: List[Tuple[str, str]] = []
        seen: Set[str] = set()
        local_targets = file_call_targets.get(source_path, set())
        sf_call_stmts = call_stmt_targets.get(source_path, set())
        decls.extend(self._extern_fwd_decls(
            local_targets, sf_call_stmts, external_names, func_def_file,
            all_param_names, h_unit_names, _resolve_ret, call_arg_counts,
            gs, seen, module_proc_map,
            bind_c_interface_names or {}))
        decls.extend(self._call_target_fwd_decls(
            local_targets, func_def_file, all_units_lower, all_param_names,
            sf_names_by_source, source_path, struct_names, seen, _resolve_ret,
            param_count_by_name, call_arg_counts, gs, module_proc_map,
            bind_c_interface_names or {},
            bind_c_interface_params or {},
            bind_c_results or {}))
        decls.extend(self._alias_target_fwd_decls(
            alias_owners or {}, gs, _resolve_ret, param_count_by_name,
            call_arg_counts, seen))

        result[curr_norm] = decls

    @staticmethod
    def _alias_target_fwd_decls(alias_owners: Dict[str, Set[str]],
                                gs: ScopedSymbolTable,
                                _resolve_ret: Callable[[str, Optional[HirSymbol]], str],
                                param_count_by_name: Dict[str, int],
                                call_arg_counts: Dict[str, int],
                                seen: Set[str]) -> List[Tuple[str, str]]:
        """Fallback decls for call targets reached through a USE-rename alias.

        One per (original name, owning module): the two are distinct linker
        symbols and the call site emits the module-mangled spelling, so a
        single name-keyed declaration would leave the other call undeclared.
        """
        decls: List[Tuple[str, str]] = []
        for orig in sorted(alias_owners):
            ret = _resolve_ret(orig, gs.get(orig))
            n_args = param_count_by_name.get(
                orig, call_arg_counts.get(orig, 1))
            for owner in sorted(alias_owners[orig]):
                sig = emit_abi_fwd_decl(ret, orig, n_args, mod_name=owner)
                if sig not in seen:
                    # The declared NAME here is deliberately not the filter
                    # key: two modules may export the same original name, so
                    # ``orig`` names two distinct declarations and the
                    # consumer's name-keyed dedup would drop the second.  A
                    # compound key keeps both while still deduping repeats.
                    decls.append((sig, f"{orig}\0{owner}"))
                    seen.add(sig)
        return decls

    def _extern_fwd_decls(self, local_targets: Set[str], sf_call_stmts: Set[str], external_names: List[str],
                          func_def_file: Dict[str, Set[DefSite]], all_param_names: Set[str], h_unit_names: Set[str],
                          _resolve_ret: Callable[[str, Optional[HirSymbol]], str], call_arg_counts: Dict[str, int], gs: ScopedSymbolTable, seen: Set[str],
                          module_proc_map: Dict[str, str],
                          bind_c_interface_names: Optional[Dict[str, str]] = None) -> List[Tuple[str, str]]:
        """Fallback decls for EXTERNAL-declared functions THIS FILE calls.

        An EXTERNAL declaration shadows the intrinsic of the same name
        (e.g. ``EXTERNAL WRITE`` + ``CALL WRITE(...)`` is a user subroutine
        call), so no INTRINSIC_NAMES exclusion applies here.
        """
        decls: List[Tuple[str, str]] = []
        for name in external_names:
            if name not in local_targets:
                continue
            if name in func_def_file:
                continue  # defined elsewhere → cross-file include handles it
            if name in all_param_names:
                continue
            if name in h_unit_names:
                continue
            if name in sf_call_stmts:
                # Called via CALL statement → subroutine → void return.
                ret = "void"
            else:
                # ``gs[name]`` raised KeyError for an EXTERNAL name that the
                # loaded set does not define (e.g. slaqz1.f's
                # ``REAL, EXTERNAL :: SLAMCH`` converted without slamch.f):
                # a missing dependency must not abort the whole conversion.
                # ``_resolve_ret`` already takes an Optional symbol and falls
                # back to the implicit type, which is what a bare external
                # with no visible definition can be known by.
                ret = _resolve_ret(name, gs.get(name.lower()))
            n_args = call_arg_counts.get(name, 1)
            # A BIND(C) procedure's linker symbol is its bare C name — the
            # declared_symbol authority must see is_bind_c here, or the
            # declaration would disagree with the call site (which invokes
            # the bare C symbol) and with the definition.
            _bind_c_name = (bind_c_interface_names or {}).get(name)
            if _bind_c_name:
                sig = f"{ret} {_bind_c_name}({', '.join(['void*'] * n_args)});"
            else:
                sig = emit_abi_fwd_decl(
                    ret, name, n_args,
                    mod_name=(module_proc_map or {}).get(name, ""))
            if sig not in seen:
                decls.append((sig, name))
                seen.add(sig)
        return decls

    def _call_target_fwd_decls(self, local_targets: Set[str], func_def_file: Dict[str, Set[DefSite]],
                               all_units_lower: Set[str], all_param_names: Set[str],
                               sf_names_by_source: Dict[str, Set[str]], source_path: str, struct_names: Set[str],
                               seen: Set[str], _resolve_ret: Callable[[str, Optional[HirSymbol]], str], param_count_by_name: Dict[str, int],
                               call_arg_counts: Dict[str, int], gs: ScopedSymbolTable, module_proc_map: Dict[str, str],
                               bind_c_interface_names: Optional[Dict[str, str]] = None,
                               bind_c_interface_params: Optional[Dict[str, list]] = None,
                               bind_c_results: Optional[Dict[str, str]] = None) -> List[Tuple[str, str]]:
        """Fallback decls for call targets undefined anywhere in the conversion."""
        # Each entry is (rendered signature, declared Fortran name) — the
        # caller consumes both halves (_merge_external_fwd_decls).
        decls: List[Tuple[str, str]] = []
        for cname in sorted(local_targets):
            if cname in func_def_file:
                continue  # defined elsewhere → cross-file include handles it
            if cname in all_units_lower:
                continue  # contained function (lambda, not ABI-exported)
            if cname in all_param_names:
                continue  # dummy argument (function pointer)
            if cname in sf_names_by_source.get(source_path, set()):
                continue  # statement function defined in THIS file (lambda)
            if derived_type_name(cname) in struct_names:
                continue
            if any(cname in s for s in seen):
                continue
            bind_c_names = bind_c_interface_names or {}
            if cname in bind_c_names:
                # BIND(C, NAME='sym') interface procedure: the call site
                # invokes the bare C symbol with C-ABI (VALUE) arguments.
                # Declare the exact C signature from the interface's
                # parameter declarations (e.g. ``INTEGER(C_INT), VALUE :: N``
                # → ``void openblas_set_num_threads(f2c_i4);``).
                params = (bind_c_interface_params or {}).get(cname, [])
                if not params:
                    # No resolvable parameter types (e.g. a C_PTR arg whose
                    # declaration is not an INTEGER/REAL/LOGICAL line): skip
                    # the declaration entirely rather than guessing a wrong
                    # signature — the call resolves through an external /
                    # system declaration (e.g. C time(3) from <ctime>).
                    continue
                # A non-VALUE interoperable dummy crosses the C boundary BY
                # ADDRESS (F2018 18.3.1), so its C parameter type is a pointer
                # to the declared type: `integer(c_int) :: n` → `f2c_i4* n`,
                # `type(c_ptr) :: e` → `void** e`.  A VALUE dummy is the type
                # itself.  This is the same rule gfortran applies (verified:
                # `strtod(c_str, &endptr)` for a non-VALUE type(c_ptr)).
                arg_tys = [p[1] if p[2] else f"{p[1]}*" for p in params]
                ret_ty = (bind_c_results or {}).get(cname) or "void"
                # A C-library symbol is declared by the system headers the
                # runtime includes (<cstdlib>, <string.h>, ...).  Emitting our
                # own prototype would CONFLICT with that declaration — the
                # derived type spells an opaque `type(c_ptr)` as `void*`, which
                # differs from the library's own (`char**` for strtod's
                # endptr), and a C function cannot be redeclared with a
                # different signature.  The call site casts the symbol to the
                # interface's type instead.  The name authority is the curated
                # C-library list, not a guess.
                from src.abi.target import CLIB_GLOBAL_FUNCTION_NAMES as _CLIB
                if bind_c_names[cname] in _CLIB:
                    continue
                sig = f"{ret_ty} {bind_c_names[cname]}({', '.join(arg_tys)});"
            else:
                ret = _resolve_ret(cname, gs.get(cname))
                n_args = param_count_by_name.get(
                    cname, call_arg_counts.get(cname, 1))
                sig = emit_abi_fwd_decl(
                    ret, cname, n_args,
                    mod_name=(module_proc_map or {}).get(cname, ""))
            decls.append((sig, cname))
            seen.add(sig)
        return decls

    @staticmethod
    def _collect_external_arg_targets(s: HirStmt, tset: Set[str], cst: Set[str], gs: ScopedSymbolTable) -> None:
        """Record EXTERNAL procedures passed as call arguments.

        E.g. ``CALL INVP3(NORM11, SUB1, ...)`` — the argument is a function
        reference, so its forward declaration must be emitted even though it
        is never directly CALLed.  The symbol table (is_external) is the
        semantic authority.
        """
        for _a in getattr(s, 'args', []):
            # ``args`` entries are HirCallArg wrappers carrying ``expr``; a
            # bare node is also accepted.  The isinstance below is what
            # proves the ``name`` read is valid.
            _ae = getattr(_a, 'expr', _a)
            if isinstance(_ae, HirVariable) and _ae.name:
                _an = _ae.name.lower()
                _asym = gs.lookup(_an)
                if _asym and getattr(_asym, 'is_external', False):
                    tset.add(_an)
                    cst.add(_an)

    @staticmethod
    def _collect_unit_and_external_names(callee_signatures: Dict[str, Any], gs: ScopedSymbolTable, all_param_names: Set[str],
                                         native_module_sigs: Optional[Dict[str, Any]] = None) -> Tuple[Set[str], Set[str], Set[str]]:
        """Build lowercased unit/contained/ENTRY/EXTERNAL name sets.

        ``callee_signatures`` (CalleeSignaturePass) is the single authority for
        every callable name in the conversion — top-level units, ENTRY points,
        and CONTAINS subprograms (recursively).  Re-deriving this set from the
        HIR duplicated the authority and missed nested CONTAINS subprograms
        (e.g. MYSTRAN's arp_deb, a contained subroutine two levels deep).

        It now also carries the procedures of NATIVE (unconverted) modules
        (``ctx.external_module_proc_sigs``), which are callable names but NOT
        units of this conversion — nothing here lowers them, their symbol
        lives in the native module's own object.  A name that is BOTH is kept
        in ``h_unit_names`` (this run does lower a unit by that name) while
        being excluded from ``all_units_lower`` (a native module exports it
        too, so a call to it is not necessarily the converted unit's) — the
        two questions have different answers, and a name-keyed set that
        subtracted once answered the first wrongly.  The EXTERNAL branch below
        is unaffected — an EXTERNAL name is a top-level procedure and keeps
        its bare symbol.
        """
        native = set(native_module_sigs or ())
        h_unit_names = set(callee_signatures.keys())
        all_units_lower = set(callee_signatures.keys()) - native
        # EXTERNAL shadows the intrinsic of the same name: the name is a
        # user procedure (subroutine/function defined outside this unit),
        # not the runtime intrinsic.  Kept so the intrinsic filter below
        # does not drop these names from per-file call targets.
        external_lower: Set[str] = set()
        for name, sym in gs.items():
            if getattr(sym, 'is_external', False) and name not in all_param_names:
                all_units_lower.add(name)
                external_lower.add(name)
        return all_units_lower, h_unit_names, external_lower

    @staticmethod
    def _unit_bodies(hu: HirUnit) -> List[List[HirStmt]]:
        """Statement bodies of a unit, including CONTAINS internal subprograms.

        A CONTAINS internal subroutine is lowered to a C++ lambda, so a CALL
        inside it never appears in any other unit's body.  Its calls are
        still calls of the host unit, so every body-walk that feeds fallback
        declaration generation must cover it (recursively: internal
        subprograms may themselves contain internal subprograms).
        """
        bodies = [hu.body]
        for child in getattr(hu, 'contains', []) or []:
            bodies.extend(ForwardDeclPass._unit_bodies(child))
        return bodies

    @staticmethod
    def _collect_file_call_targets(h_units: List[HirUnit], gs: ScopedSymbolTable, ctx: PassContext, external_lower: Set[str]) -> Tuple[Dict[str, Set[str]], Dict[str, Set[str]], Dict[str, Dict[str, Set[str]]]]:
        """Collect per-source-file CALL/function targets for fallback decls."""
        from src.intrinsics import INTRINSIC_NAMES
        # Only functions a file actually calls may get a fallback decl;
        # functions defined elsewhere are handled via cross-file #include.
        interface_map: Dict[str, list] = ctx.interface_map or {}
        file_call_targets: Dict[str, Set[str]] = {}
        # CALL-statement targets per file (subroutine calls), never filtered
        # by INTRINSIC_NAMES — used to resolve the return type of an
        # EXTERNAL-shadowing name to void (a CALL target is a subroutine).
        call_stmt_targets: Dict[str, Set[str]] = {}
        for hu in h_units:
            sf = hu.source_file or "_unknown_"
            tset = file_call_targets.setdefault(sf, set())
            cst = call_stmt_targets.setdefault(sf, set())
            for body in ForwardDeclPass._unit_bodies(hu):
                for s in body:
                    if isinstance(s, HirCall) and hasattr(s, 'name'):
                        # The callee the CALL reaches, not the spelling it is
                        # written with: a type-bound call's ``name`` is its
                        # BINDING (``o%bump``), which no translation unit
                        # defines — the reachable procedure is its
                        # designator's ``bound_target``.
                        _cn = reached_call_name(s)
                        tset.add(_cn)
                        cst.add(_cn)
                    collect_func_calls(s, tset, include_names=external_lower,
                                       call_stmt_result=cst, gs=gs)
                    ForwardDeclPass._collect_external_arg_targets(s, tset, cst, gs)
            # A CRAY POINTEE is DATA, not a call target.  ``write(6,*) x(1)``
            # is a SUBSCRIPT, but ``collect_func_calls`` cannot tell it from a
            # reference to a procedure — it sees ``name(expr)`` and the
            # pointee's array-ness is only stated by the POINTER statement.
            # Emitting a forward declaration for it declared a PROCEDURE the
            # body then subscripted: "'arr2' was not declared in this scope"
            # once the declaration walk (correctly) no longer made it a
            # function (measured: cray_pointer_basic's ``pointer (parr2,
            # arr2(3))``).  The symbol table is the authority here, exactly as
            # it is for every other call target this pass classifies.
            #
            # The lookup is made IN THIS UNIT's scope: the pointee is annotated
            # per scope, and ``lookup_current`` with no scope set answers for
            # whichever unit was entered last — which is how this filter
            # silently did nothing on the first attempt.
            _saved_unit = gs.current_unit_context()
            gs.set_current_unit(hu.name.lower() if hu.name else None,
                                file_id=hu.file_id or "")
            try:
                _pointees = {
                    n for n in tset
                    if getattr(gs.lookup_current(n), 'is_cray_pointee', False)
                    or getattr(gs.lookup_current(n), 'cray_pointer_name', '')}
            finally:
                gs.set_current_unit_context(_saved_unit)
            tset -= _pointees
            cst -= _pointees
        # Remove non-BIND(C) interface names — they are not real callable
        # functions (abstract interface bodies only describe signatures).
        # BIND(C, NAME='sym') interface procedures ARE real C functions: the
        # call site invokes the bare C symbol, so it needs a fallback C
        # forward declaration (MYSTRAN SET_BLAS_THREADS
        # OPENBLAS_SET_NUM_THREADS_C → openblas_set_num_threads).
        bind_c_iface = set((ctx.bind_c_interface_names or {}).keys())
        # USE-rename aliases (e.g. "process => long_subroutine_name") are
        # local spellings, not external function names — but the call site
        # lowers to the ORIGINAL name under its OWNING module, so the decl
        # must be emitted for (owner, original), not dropped.
        #
        # The owner is what a flat name -> module map cannot supply when two
        # modules export the same original name: ``shared_a => shared`` and
        # ``shared_b => shared`` resolve to two different modules from ONE
        # file, so the override is keyed per source file.  Which module an
        # alias came from is recorded where the USE was scanned
        # (ModuleUsePass.rename_owner) — never re-derived here.
        rename_map = ctx.module_rename_map or {}
        rename_owner = ctx.module_rename_owner or {}
        all_alias_names: Set[str] = set()
        # sf -> original name -> the set of modules it resolves to FROM THIS
        # FILE.  A set, and keyed by (file, original), because one file may
        # hold ``shared_a => shared`` (from a_m) and ``shared_b => shared``
        # (from b_m) at once: two DISTINCT declarations are required, which a
        # name-keyed map cannot represent.
        file_alias_owners: Dict[str, Dict[str, Set[str]]] = {}
        for hu in h_units:
            sf = hu.source_file or "_unknown_"
            called_here = file_call_targets.get(sf, set())
            for unit in [hu] + list(getattr(hu, 'contains', []) or []):
                uname = (getattr(unit, 'name', '') or '').lower()
                u_renames = rename_map.get((unit.file_id, uname), {})
                for local, orig in u_renames.items():
                    all_alias_names.add(local)
                    # ONLY when this file actually CALLS the alias, and the
                    # target really is a procedure.  A USE rename also covers
                    # VARIABLES — ``use names_mod2, only: tbl => table`` for an
                    # ARRAY — and such a variable IS call-shaped in the HIR
                    # (Fortran's ``name(expr)`` ambiguity: ast_to_hir models an
                    # element reference as a HirFunctionCall when the array is
                    # not visible to it).  Declaring it as a function collides
                    # with its own extern declaration
                    # ("redeclared as different kind of entity" —
                    # gap_char_ret_module_array_elem_arg_variant).  The
                    # SYMBOL TABLE is the authority for procedure-vs-array, the
                    # same one lowering keys its array-as-call branch on.
                    if local not in called_here:
                        continue
                    # Probe BOTH spellings: the symbol table is keyed by the
                    # ORIGINAL name for a USE-imported entity (``tbl`` is not
                    # a symbol at all; ``table`` is, with is_array=True).
                    if _alias_targets_array(gs, local, orig):
                        continue
                    owner = rename_owner.get((local, orig))
                    if owner:
                        file_alias_owners.setdefault(sf, {}).setdefault(
                            orig, set()).add(owner)
        intrin_lower = {n.lower() for n in INTRINSIC_NAMES}
        for sf in list(file_call_targets):
            file_call_targets[sf] -= (set(interface_map.keys())
                                      - bind_c_iface)
            # EXTERNAL-shadowed intrinsic names are user procedures, not
            # intrinsics — keep them as call targets so a fallback decl is
            # emitted for them.
            file_call_targets[sf] -= (intrin_lower - external_lower)
            file_call_targets[sf] -= all_alias_names
        return file_call_targets, call_stmt_targets, file_alias_owners

    @staticmethod
    def _build_indexed_lookups(h_units: List[HirUnit], impl_types: Dict[tuple, Dict[str, Any]], array_result_funcs: Set[str],
                               entry_names: Set[str]) -> Tuple[Dict[str, str], Dict[str, HirUnit], Set[str], Dict[str, CppType], Dict[str, int]]:
        """Prebuild O(1) lookup indexes used by return-type resolution."""
        # ── file_id is available directly on each HirUnit ──
        file_id_map = {hu.source_file: hu.file_id for hu in h_units if hu.source_file}

        # ── Indexed lookups (replace O(h_units)/O(impl_types) linear scans) ──
        from src.cpp_ir.cpp_types import CppStringType
        unit_by_name: Dict[str, HirUnit] = {}
        for hu in h_units:
            if hu.name and hu.name.lower() not in unit_by_name:
                unit_by_name[hu.name.lower()] = hu
        # ctx.entry_names (CalleeSignaturePass) is the authority for ENTRY
        # names — re-scanning hu.entries here duplicated it.
        entry_by_name: Set[str] = set(entry_names or ())
        impl_type_by_name: Dict[str, CppType] = {}
        for (_fid, _uname), types in impl_types.items():
            for nm, ct in types.items():
                if nm not in impl_type_by_name:
                    impl_type_by_name[nm] = ct
        param_count_by_name: Dict[str, int] = {}
        for hu in h_units:
            if hu.name:
                n = hu.name.lower()
                if n not in param_count_by_name:
                    real_params = [hp for hp in hu.params
                                   if hp.name and not hp.is_alternate_return]
                    hidden = sum(1 for hp in hu.params
                                 if hp.name
                                 and needs_hidden_char_len(hp.is_assumed_char,
                                                           hp.cpp_type))
                    extra = 0
                    if (hu.kind == HirUnitKind.FUNCTION
                            and isinstance(hu.return_type, CppStringType)
                            and hu.return_type.length == -1):
                        extra = 2
                    if n in array_result_funcs:
                        extra += 1
                    param_count_by_name[n] = len(real_params) + hidden + extra
        for hu in h_units:
            for entry in getattr(hu, 'entries', []):
                if entry.name:
                    n = entry.name.lower()
                    if n not in param_count_by_name:
                        real_params = [hp for hp in entry.params
                                       if hp.name and not hp.is_alternate_return]
                        hidden = sum(1 for hp in entry.params
                                     if hp.name
                                     and needs_hidden_char_len(
                                         hp.is_assumed_char, hp.cpp_type))
                        param_count_by_name[n] = len(real_params) + hidden
        # NOTE: a NATIVE (unconverted) module's procedure deliberately does
        # NOT contribute to ``param_count_by_name``.  That table answers "how
        # many ABI slots does THIS conversion's definition of the name carry",
        # and it is keyed by bare name — a native module may export a ``foo``
        # that has nothing to do with an unrelated call to ``foo`` in this
        # file (and the flat module_proc_map already cannot tell them apart).
        # The slot count a fallback declaration needs is the CALL SITE's,
        # which is what ``call_arg_counts`` measures; overriding it with
        # another entity's arity narrowed the declaration and broke the build.
        return (file_id_map, unit_by_name, entry_by_name,
                impl_type_by_name, param_count_by_name)

    @staticmethod
    def _collect_stmt_func_callee_types(h_units: List[HirUnit], gs: ScopedSymbolTable) -> Tuple[Dict[str, Set[str]], Dict[str, Dict[str, CppType]]]:
        """Per-source statement-function names and callee return types."""
        # A statement function is local to its defining program unit, so the
        # role lives on the unit-scope symbol (see StatementFunctionPass).
        # Only calls made INSIDE that file resolve to the unit's lambda —
        # a same-named call in another file is an external procedure and
        # must still get a fallback decl.
        #
        # Aggregation is per SOURCE FILE, matching the fallback-decl output
        # (ctx._external_fwd_decls is keyed by source path — a file emits one
        # declaration per name).  Same-file multi-unit name collisions (unit A
        # defines stmt func F while unit B calls an external F) fall back to
        # first-unit-wins
        # set was wrong across ALL files, so per-file is strictly closer to
        # Fortran semantics.
        #
        # The callee-type half is the explicit replacement for the implicit
        # ``set_current_unit`` left behind by earlier passes: a file-level
        # fallback decl must reflect what the CALLING unit declared (e.g.
        # ``INTEGER CFRUNC`` beside ``EXTERNAL CFRUNC``), while the
        # global-scope EXTERNAL symbol carries no type.
        sf_names_by_source: Dict[str, Set[str]] = {}
        file_callee_types: Dict[str, Dict[str, CppType]] = {}
        for hu in h_units:
            sf = hu.source_file or "_unknown_"
            gs.set_current_unit(hu.name.lower() if hu.name else None,
                                file_id=hu.file_id or "")
            for n in gs.current_scope_keys():
                _s = gs.lookup_current(n)
                if _s is None:
                    continue
                if getattr(_s, 'is_stmt_func', False):
                    sf_names_by_source.setdefault(sf, set()).add(n)
                # Only procedure-like symbols may contribute a callee return
                # type — EXTERNAL declarations, statement functions, or names
                # actually called as functions in this unit.  A plain local
                # variable (e.g. `INTEGER X`) must not skew the fallback decl
                # of a same-named EXTERNAL call in a sibling unit.
                _is_callee_like = (
                    getattr(_s, 'is_external', False)
                    or getattr(_s, 'is_stmt_func', False)
                    or getattr(_s, 'used_as_function', False))
                _callee_type = _s.cpp_type
                if _is_callee_like and _callee_type is not None:
                    file_callee_types.setdefault(sf, {}).setdefault(
                        n, _callee_type)
        gs.set_current_unit(None)
        return sf_names_by_source, file_callee_types

    def _emit_all_file_fwd_decls(self, h_units: List[HirUnit], file_id_map: Dict[str, str], file_call_targets: Dict[str, Set[str]],
                                 call_stmt_targets: Dict[str, Set[str]], func_def_file: Dict[str, Set[DefSite]],
                                 all_param_names: Set[str], h_unit_names: Set[str], sf_names_by_source: Dict[str, Set[str]],
                                 struct_names: Set[str], impl_type_by_name: Dict[str, CppType], unit_by_name: Dict[str, HirUnit],
                                 entry_by_name: Set[str], alt_return_targets: Set[str], array_result_funcs: Set[str],
                                 file_callee_types: Dict[str, Dict[str, CppType]], call_arg_counts: Dict[str, int],
                                 param_count_by_name: Dict[str, int], gs: ScopedSymbolTable, all_units_lower: Set[str],
                                 module_proc_map: Dict[str, str],
                                 native_module_sigs: Optional[Dict[str, Any]] = None,
                                 bind_c_interface_names: Optional[Dict[str, str]] = None,
                                 bind_c_interface_params: Optional[Dict[str, list]] = None,
                                 bind_c_results: Optional[Dict[str, str]] = None,
                                 file_alias_owners: Optional[Dict[str, Dict[str, Set[str]]]] = None) -> Dict[str, List[Tuple[str, str]]]:
        """Emit per-source forward declarations with memoized return types."""
        # ── Precompute EXTERNAL names (don't rescan all gs per source) ──
        external_names = [name for name, sym in gs.items()
                          if getattr(sym, 'is_external', False)]
        native_sigs = native_module_sigs or {}

        # ── Memoized ret-type resolver ──
        # Keyed by (source_path, name): the caller unit-scope type is a
        # per-file input, so a name resolved in one file must not be reused
        # for a same-named call in another file.
        ret_memo: Dict[tuple, str] = {}

        def _resolve_ret(name: str, sym: Optional[HirSymbol]) -> str:
            _key = (source_path, name)
            if _key not in ret_memo:
                caller_cpp = file_callee_types.get(source_path, {}).get(name)
                ret_memo[_key] = self._resolve_ret_type(
                    name, sym, impl_type_by_name, unit_by_name, entry_by_name,
                    alt_return_targets, array_result_funcs,
                    caller_cpp_type=caller_cpp,
                    native_return_type=(native_sigs.get(name) or {}
                                        ).get("return_type"))
            return ret_memo[_key]

        result: Dict[str, List[Tuple[str, str]]] = {}
        # Group h_units by source_path
        sources = sorted({hu.source_file or "_unknown_" for hu in h_units})
        for source_path in sources:
            self._emit_file_fwd_decls(
                source_path, file_id_map, file_call_targets,
                call_stmt_targets, external_names, func_def_file,
                all_param_names, h_unit_names, sf_names_by_source,
                struct_names, _resolve_ret, call_arg_counts,
                param_count_by_name, result, gs, all_units_lower,
                module_proc_map, native_sigs, bind_c_interface_names,
                bind_c_interface_params, bind_c_results,
                (file_alias_owners or {}).get(source_path, {}))
        return result

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        gs = ctx.global_symbols
        h_units = ctx.hir_units or []
        impl_types = ctx.implicit_types or {}
        array_result_funcs = ctx.array_result_functions or set()
        struct_names: Set[str] = set()
        for file_defs in (ctx.struct_defs or {}).values():
            for sd in file_defs:
                struct_names.add(sd.name.lower())

        # ── Build call arg counts ──
        # Track which call targets have alternate returns (from call sites)
        alt_return_targets: Set[str] = set()
        call_arg_counts = max_call_arg_counts(h_units, gs=gs)
        for hu in h_units:
            self._collect_alt_return_targets(hu, alt_return_targets)

        # ── Build all unit names (for exclusion) ──
        # Dummy-parameter names come from callee_signatures (the single
        # authority for every callee's parameter list) — re-scanning HIR
        # params here duplicated it.
        #
        # Entries marked ``external_module`` are NATIVE (unconverted) modules'
        # procedures: their dummies are not dummies of anything in THIS
        # conversion, and this set means "a local name is a dummy of a unit
        # here, so a call that shares it is that unit's own function pointer".
        # Counting them would make an unrelated call target that merely shares
        # a native procedure's dummy name lose its declaration.
        all_param_names: Set[str] = {
            hp.name.lower()
            for sig in (ctx.callee_signatures or {}).values()
            if not sig.get("external_module")
            for hp in sig.get("params", []) if hp.name}
        all_units_lower, h_unit_names, external_lower = \
            self._collect_unit_and_external_names(
                ctx.callee_signatures or {}, gs, all_param_names,
                ctx.external_module_proc_sigs or {})

        (file_call_targets, call_stmt_targets,
         file_alias_owners) = self._collect_file_call_targets(
            h_units, gs, ctx, external_lower)
        (file_id_map, unit_by_name, entry_by_name, impl_type_by_name,
         param_count_by_name) = self._build_indexed_lookups(
            h_units, impl_types, array_result_funcs, ctx.entry_names or set())
        sf_names_by_source, file_callee_types = \
            self._collect_stmt_func_callee_types(h_units, gs)

        # ── Build decls per source file ──
        # A type-bound binding's target is ADDRESS-TAKEN by the
        # ``poly_bindings<T>`` table the emitter publishes beside the struct,
        # so that procedure must be DECLARED in the same header even when this
        # file never CALLS it: a generic binding names several specifics and a
        # given call site dispatches to exactly one of them, while the table
        # still lists every non-deferred one (F2018 15.5.2.4).  Feeds the same
        # target set the call sites do, so one rendering path declares both —
        # and the mangling stays ``module_proc_map``'s answer, which is what
        # the table itself renders.
        #
        # Without it the table referenced a symbol nothing declared
        # ("'take_arr' was not declared in this scope; did you mean
        # 'take_scalar'" — measured:
        # gap_generic_binding_absent_module_type_splitdim_variant, whose
        # generic ``feed`` has two specifics and whose call reaches only
        # ``take_scalar``).
        #
        # The struct set is the one the lowering emits per file
        # (``lower_to_cppir`` extends a file's ``struct_defs`` with its
        # ``external_struct_defs``), read through ``file_id_map`` — the same
        # source→file identity every other per-file decision here uses.
        for _path, _fid in file_id_map.items():
            _sd_list = (list((ctx.struct_defs or {}).get(_fid, []) or [])
                        + list((ctx.external_struct_defs or {})
                               .get(_fid, []) or []))
            for _sd in _sd_list:
                for _b in (getattr(_sd, 'bindings', None) or []):
                    _tgt = (getattr(_b, 'target', '') or '').lower()
                    if _tgt and getattr(_b, 'name', '') \
                            and not getattr(_b, 'deferred', False):
                        file_call_targets.setdefault(_path, set()).add(_tgt)
        func_def_file: Dict[str, Set[DefSite]] = ctx.func_def_file or {}
        result = self._emit_all_file_fwd_decls(
            h_units, file_id_map, file_call_targets,
            call_stmt_targets, func_def_file,
            all_param_names, h_unit_names, sf_names_by_source,
            struct_names, impl_type_by_name, unit_by_name,
            entry_by_name, alt_return_targets, array_result_funcs,
            file_callee_types, call_arg_counts, param_count_by_name,
            gs, all_units_lower, ctx.module_proc_map or {},
            ctx.external_module_proc_sigs or {},
            ctx.bind_c_interface_names or {},
            ctx.bind_c_interface_params or {},
            ctx.bind_c_results or {},
            file_alias_owners)

        ctx._external_fwd_decls = result
        return PassResult.success(input_data)

    @staticmethod
    def _resolve_ret_type(name: str, sym: Optional[HirSymbol], impl_type_by_name: Dict[str, CppType],
                          unit_by_name: Dict[str, HirUnit], entry_by_name: Set[str],
                          alt_return_targets: Optional[Set[str]] = None,
                          array_result_funcs: Optional[Set[str]] = None,
                          caller_cpp_type: Optional[CppType] = None,
                          native_return_type: Optional[CppType] = None) -> str:
        """Determine the C++ return type for a function name.

        All lookups are O(1) dict/set probes against prebuilt indexes
        (no linear scans).  ``caller_cpp_type`` (the calling unit's own
        declaration of *name*) takes precedence over the global-scope
        symbol: the unit's declaration is authoritative for the call.
        ``native_return_type`` is the return type declared by a procedure of a
        NATIVE (unconverted) module (``ctx.external_module_proc_sigs``) — the
        same authority ``callee_signatures`` carries, read here because the
        fallback declaration is emitted from this pass; without it a native
        module FUNCTION was declared with the caller's implicit-typing default
        (``f2c_real``) and the header's declaration disagreed with the symbol
        the native object defines.
        """
        # 0) Array-valued function → hidden-parameter ABI → void
        if array_result_funcs and name in array_result_funcs:
            return "void"

        # 0b) Caller unit-scope declaration (unit scope is authoritative)
        if caller_cpp_type is not None and not is_void_cpp_type(caller_cpp_type):
            ret = ForwardDeclPass._cpp_type_ret_name(caller_cpp_type)
            if ret is not None:
                return ret

        # 0c) The procedure's own declaration in a native module.  A
        # CHARACTER result keeps the pre-existing answer: its ABI is the
        # hidden-buffer convention, and whether the CALL SITE uses that
        # convention is decided by ``assumed_char_returns`` (CharLenResolution,
        # converted units only) — declaring ``void`` from a native
        # declaration here made the declaration and the call site disagree and
        # the assignment did not compile.  The void/subroutine case is stated
        # as the void CppType (``_proc_signature``), so a native SUBROUTINE is
        # no longer silently implicit-typed.
        if native_return_type is not None \
                and not isinstance(native_return_type, CppStringType):
            ret = ForwardDeclPass._cpp_type_ret_name(native_return_type)
            if ret is not None:
                return ret
            return "void"

        # 1) From HirSymbol.cpp_type
        if sym and not is_void_cpp_type(sym.cpp_type):
            ret = ForwardDeclPass._cpp_type_ret_name(sym.cpp_type)
            if ret is not None:
                return ret

        # 2) SUBROUTINE (with or without alternate returns)
        hu = unit_by_name.get(name)
        if hu is not None and hu.kind == HirUnitKind.SUBROUTINE:
            if any(hp.is_alternate_return for hp in hu.params):
                return F2C_INTEGER_NAME
            return "void"  # Regular subroutine → void

        # 3) SUBROUTINE ENTRY → void
        if name in entry_by_name:
            return "void"

        # 3b) Cross-file call target with alternate returns (detected from call sites)
        if alt_return_targets and name in alt_return_targets:
            return F2C_INTEGER_NAME

        # 4) From implicit_types
        ct = impl_type_by_name.get(name)
        if ct is not None and hasattr(ct, 'name') and ct.name:
            return ct.name

        # 5) Default IMPLICIT typing (per-unit rules already applied to gs).
        return default_implicit_type_name(name) if name else F2C_REAL_NAME

    @staticmethod
    def _cpp_type_ret_name(cpp_type: Optional[CppType]) -> Optional[str]:
        """C++ return-type name for a cpp_type; "void" for CHARACTER/void."""
        from src.cpp_ir.cpp_types import CppStringType
        if cpp_type is None or is_void_cpp_type(cpp_type):
            return None
        # CHARACTER function → hidden-parameter ABI → void
        if isinstance(cpp_type, CppStringType):
            return "void"
        if hasattr(cpp_type, 'name'):
            return cpp_type.name
        return None

    @staticmethod
    def _collect_alt_return_targets(hu: HirUnit, result: Set[str]) -> None:
        """Collect names of call targets that have alternate return labels."""
        from src.hir.nodes import HirCall
        def _scan(n: Any) -> None:
            if isinstance(n, HirCall) and n.alt_return_labels:
                result.add(n.name.lower())
            if hasattr(n, 'args'):
                for a in n.args:
                    _scan(a.expr if hasattr(a, 'expr') else a)
            # Nested statement bodies through the shared authority.  The
            # four-name list this replaced omitted `cases`/`default_body`, so
            # a CALL with alternate returns inside a SELECT CASE branch got
            # no entry here and its fallback declaration used the default
            # implicit return type instead of the integer alt-return status
            # (round-21 audit, H-5).
            for _ba in CONSTRUCT_BODY_ATTRS:
                _children = getattr(n, _ba, None)
                if isinstance(_children, list):
                    for s in _children:
                        _scan(s)
            if hasattr(n, 'target'):
                _scan(n.target)
            if hasattr(n, 'value'):
                _scan(n.value)
            if hasattr(n, 'start'):
                _scan(n.start)
            if hasattr(n, 'end'):
                _scan(n.end)
            # Expression children (HirBinaryOp.left/right, HirUnaryOp.operand,
            # subscripts, substring bounds, member target) — a call nested
            # inside an expression must be visited too.
            if hasattr(n, 'left'):
                _scan(n.left)
            if hasattr(n, 'right'):
                _scan(n.right)
            if hasattr(n, 'operand'):
                _scan(n.operand)
            if hasattr(n, 'step'):
                _scan(n.step)
            # ``base`` is not a field of any HIR node — the guard that named
            # it was dead code (round-22 audit).  Subscripts live in
            # ``indices``, which is what actually needs visiting.
            if hasattr(n, 'indices') and isinstance(n.indices, list):
                for s in n.indices:
                    _scan(s)
            if hasattr(n, 'elements') and isinstance(n.elements, list):
                for s in n.elements:
                    _scan(s)
        for body in ForwardDeclPass._unit_bodies(hu):
            for s in body:
                _scan(s)
