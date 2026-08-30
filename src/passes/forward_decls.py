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
from typing import Dict, List, Set, Optional

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import is_void_cpp_type
from src.cpp_ir.emitter import emit_abi_fwd_decl
from src.hir.implicit import default_implicit_type_name
from src.hir.nodes import HirUnitKind, HirCall, HirVariable
from src.passes.hir_utils import collect_func_calls
from src.abi.calling import needs_hidden_char_len
from src.abi.names import F2C_INTEGER_CTOR, F2C_REAL_CTOR

# Names handled by lowering.call_hir._lower_builtin_runtime() — lowered to
# direct C++ calls (fflush, std::exit, etc.), not to ABI-wrapped extern "C"
# functions.  These are listed in INTRINSIC_NAMES in src/intrinsics.py,
# so they are already excluded from forward declarations at line 103 below.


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
                          "bind_c_interface_params", "callee_signatures",
                          "entry_names", "module_proc_map"}
    produces: Set[str] = {"_external_fwd_decls"}

    def _emit_file_fwd_decls(self, source_path, file_id_map, file_call_targets,
                              call_stmt_targets, external_names, func_def_file,
                              all_param_names, h_unit_names, sf_names_by_source,
                              struct_names, _resolve_ret, call_arg_counts,
                              param_count_by_name, result, gs, all_units_lower,
                              module_proc_map,
                              bind_c_interface_names=None,
                              bind_c_interface_params=None):
        """Emit fallback forward declarations for one source file."""
        curr_norm = os.path.normpath(source_path)
        decls: List[str] = []
        seen: Set[str] = set()
        local_targets = file_call_targets.get(source_path, set())
        sf_call_stmts = call_stmt_targets.get(source_path, set())
        decls.extend(self._extern_fwd_decls(
            local_targets, sf_call_stmts, external_names, func_def_file,
            all_param_names, h_unit_names, _resolve_ret, call_arg_counts,
            gs, seen, module_proc_map))
        decls.extend(self._call_target_fwd_decls(
            local_targets, func_def_file, all_units_lower, all_param_names,
            sf_names_by_source, source_path, struct_names, seen, _resolve_ret,
            param_count_by_name, call_arg_counts, gs, module_proc_map,
            bind_c_interface_names or {},
            bind_c_interface_params or {}))

        result[curr_norm] = decls

    def _extern_fwd_decls(self, local_targets, sf_call_stmts, external_names,
                          func_def_file, all_param_names, h_unit_names,
                          _resolve_ret, call_arg_counts, gs, seen,
                          module_proc_map) -> List[str]:
        """Fallback decls for EXTERNAL-declared functions THIS FILE calls.

        An EXTERNAL declaration shadows the intrinsic of the same name
        (e.g. ``EXTERNAL WRITE`` + ``CALL WRITE(...)`` is a user subroutine
        call), so no INTRINSIC_NAMES exclusion applies here.
        """
        decls: List[str] = []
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
                ret = _resolve_ret(name, gs[name])
            n_args = call_arg_counts.get(name, 1)
            sig = emit_abi_fwd_decl(
                ret, name, n_args,
                mod_name=(module_proc_map or {}).get(name, ""))
            if sig not in seen:
                decls.append((sig, name))
                seen.add(sig)
        return decls

    def _call_target_fwd_decls(self, local_targets, func_def_file,
                               all_units_lower, all_param_names,
                               sf_names_by_source, source_path, struct_names,
                               seen, _resolve_ret, param_count_by_name,
                               call_arg_counts, gs, module_proc_map,
                               bind_c_interface_names=None,
                               bind_c_interface_params=None) -> List[str]:
        """Fallback decls for call targets undefined anywhere in the conversion."""
        decls: List[str] = []
        for cname in sorted(local_targets):
            if cname in func_def_file:
                continue  # defined elsewhere → cross-file include handles it
            if cname in all_units_lower:
                continue  # contained function (lambda, not ABI-exported)
            if cname in all_param_names:
                continue  # dummy argument (function pointer)
            if cname in sf_names_by_source.get(source_path, set()):
                continue  # statement function defined in THIS file (lambda)
            if cname in struct_names:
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
                arg_tys = [p[1] for p in params]
                sig = f"void {bind_c_names[cname]}({', '.join(arg_tys)});"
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
    def _collect_external_arg_targets(s, tset, cst, gs) -> None:
        """Record EXTERNAL procedures passed as call arguments.

        E.g. ``CALL INVP3(NORM11, SUB1, ...)`` — the argument is a function
        reference, so its forward declaration must be emitted even though it
        is never directly CALLed.  The symbol table (is_external) is the
        semantic authority.
        """
        for _a in getattr(s, 'args', []):
            _ae = getattr(_a, 'expr', _a)
            if isinstance(_ae, HirVariable) \
                    and getattr(_ae, 'name', ''):
                _an = _ae.name.lower()
                _asym = gs.lookup(_an)
                if _asym and getattr(_asym, 'is_external', False):
                    tset.add(_an)
                    cst.add(_an)

    @staticmethod
    def _collect_unit_and_external_names(callee_signatures, gs, all_param_names):
        """Build lowercased unit/contained/ENTRY/EXTERNAL name sets.

        ``callee_signatures`` (CalleeSignaturePass) is the single authority for
        every callable name in the conversion — top-level units, ENTRY points,
        and CONTAINS subprograms (recursively).  Re-deriving this set from the
        HIR duplicated the authority and missed nested CONTAINS subprograms
        (e.g. MYSTRAN's arp_deb, a contained subroutine two levels deep).
        """
        h_unit_names = set(callee_signatures.keys())
        all_units_lower = set(h_unit_names)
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
    def _unit_bodies(hu) -> List[list]:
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
    def _collect_file_call_targets(h_units, gs, ctx, external_lower):
        """Collect per-source-file CALL/function targets for fallback decls."""
        from src.ast_nodes import INTRINSIC_NAMES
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
                        tset.add(s.name.lower())
                        cst.add(s.name.lower())
                    collect_func_calls(s, tset, include_names=external_lower,
                                       call_stmt_result=cst, gs=gs)
                    ForwardDeclPass._collect_external_arg_targets(s, tset, cst, gs)
        # Remove non-BIND(C) interface names — they are not real callable
        # functions (abstract interface bodies only describe signatures).
        # BIND(C, NAME='sym') interface procedures ARE real C functions: the
        # call site invokes the bare C symbol, so it needs a fallback C
        # forward declaration (MYSTRAN SET_BLAS_THREADS
        # OPENBLAS_SET_NUM_THREADS_C → openblas_set_num_threads).
        bind_c_iface = set((ctx.bind_c_interface_names or {}).keys())
        # Remove USE-rename aliases (e.g. "process => long_subroutine_name" —
        # 'process' is a local alias, not an external function name).
        # The rename resolution in lowering will translate it to the original name.
        rename_map = ctx.module_rename_map or {}
        all_alias_names = set()
        for unit_renames in rename_map.values():
            all_alias_names.update(unit_renames.keys())
        intrin_lower = {n.lower() for n in INTRINSIC_NAMES}
        for sf in list(file_call_targets):
            file_call_targets[sf] -= (set(interface_map.keys())
                                      - bind_c_iface)
            # EXTERNAL-shadowed intrinsic names are user procedures, not
            # intrinsics — keep them as call targets so a fallback decl is
            # emitted for them.
            file_call_targets[sf] -= (intrin_lower - external_lower)
            file_call_targets[sf] -= all_alias_names
        return file_call_targets, call_stmt_targets

    @staticmethod
    def _build_indexed_lookups(h_units, impl_types, array_result_funcs,
                               entry_names):
        """Prebuild O(1) lookup indexes used by return-type resolution."""
        # ── file_id is available directly on each HirUnit ──
        file_id_map = {hu.source_file: hu.file_id for hu in h_units if hu.source_file}

        # ── Indexed lookups (replace O(h_units)/O(impl_types) linear scans) ──
        from src.cpp_ir.cpp_types import CppStringType
        unit_by_name: Dict[str, object] = {}
        for hu in h_units:
            if hu.name and hu.name.lower() not in unit_by_name:
                unit_by_name[hu.name.lower()] = hu
        # ctx.entry_names (CalleeSignaturePass) is the authority for ENTRY
        # names — re-scanning hu.entries here duplicated it.
        entry_by_name: Set[str] = set(entry_names or ())
        impl_type_by_name: Dict[str, object] = {}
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
        return (file_id_map, unit_by_name, entry_by_name,
                impl_type_by_name, param_count_by_name)

    @staticmethod
    def _collect_stmt_func_callee_types(h_units, gs):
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
        file_callee_types: Dict[str, Dict[str, object]] = {}
        for hu in h_units:
            sf = hu.source_file or "_unknown_"
            gs.set_current_unit(hu.name.lower() if hu.name else None)
            for n in gs.current_scope_keys():
                _s = gs.lookup_current(n)
                if _s is None:
                    continue
                if getattr(_s, 'is_stmt_func', False):
                    sf_names_by_source.setdefault(sf, set()).add(n)
                # Only procedure-like symbols may contribute a callee return
                # type: EXTERNAL declarations, statement functions, or names
                # actually called as functions in this unit.  A plain local
                # variable (e.g. `INTEGER X`) must not skew the fallback decl
                # of a same-named EXTERNAL call in a sibling unit.
                _is_callee_like = (
                    getattr(_s, 'is_external', False)
                    or getattr(_s, 'is_stmt_func', False)
                    or getattr(_s, 'used_as_function', False))
                if _is_callee_like and getattr(_s, 'cpp_type', None) is not None:
                    file_callee_types.setdefault(sf, {}).setdefault(n, _s.cpp_type)
        gs.set_current_unit(None)
        return sf_names_by_source, file_callee_types

    def _emit_all_file_fwd_decls(self, h_units, file_id_map, file_call_targets,
                                 call_stmt_targets, func_def_file,
                                 all_param_names, h_unit_names, sf_names_by_source,
                                 struct_names, impl_type_by_name, unit_by_name,
                                 entry_by_name, alt_return_targets, array_result_funcs,
                                 file_callee_types, call_arg_counts,
                                 param_count_by_name, gs, all_units_lower,
                                 module_proc_map,
                                 bind_c_interface_names=None,
                                 bind_c_interface_params=None) -> Dict[str, List[str]]:
        """Emit per-source forward declarations with memoized return types."""
        # ── Precompute EXTERNAL names (don't rescan all gs per source) ──
        external_names = [name for name, sym in gs.items()
                          if getattr(sym, 'is_external', False)]

        # ── Memoized ret-type resolver ──
        # Keyed by (source_path, name): the caller unit-scope type is a
        # per-file input, so a name resolved in one file must not be reused
        # for a same-named call in another file.
        ret_memo: Dict[tuple, str] = {}

        def _resolve_ret(name, sym) -> str:
            _key = (source_path, name)
            if _key not in ret_memo:
                caller_cpp = file_callee_types.get(source_path, {}).get(name)
                ret_memo[_key] = self._resolve_ret_type(
                    name, sym, impl_type_by_name, unit_by_name, entry_by_name,
                    alt_return_targets, array_result_funcs,
                    caller_cpp_type=caller_cpp)
            return ret_memo[_key]

        result: Dict[str, List[str]] = {}
        # Group h_units by source_path
        sources = sorted({hu.source_file or "_unknown_" for hu in h_units})
        for source_path in sources:
            self._emit_file_fwd_decls(
                source_path, file_id_map, file_call_targets,
                call_stmt_targets, external_names, func_def_file,
                all_param_names, h_unit_names, sf_names_by_source,
                struct_names, _resolve_ret, call_arg_counts,
                param_count_by_name, result, gs, all_units_lower,
                module_proc_map, bind_c_interface_names,
                bind_c_interface_params)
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
        call_arg_counts: Dict[str, int] = {}
        # Track which call targets have alternate returns (from call sites)
        alt_return_targets: Set[str] = set()
        for hu in h_units:
            self._count_call_args(hu, call_arg_counts, gs=gs)
            self._collect_alt_return_targets(hu, alt_return_targets)

        # ── Build all unit names (for exclusion) ──
        # Dummy-parameter names come from callee_signatures (the single
        # authority for every callee's parameter list) — re-scanning HIR
        # params here duplicated it.
        all_param_names: Set[str] = {
            hp.name.lower()
            for sig in (ctx.callee_signatures or {}).values()
            for hp in sig.get("params", []) if hp.name}
        all_units_lower, h_unit_names, external_lower = \
            self._collect_unit_and_external_names(
                ctx.callee_signatures or {}, gs, all_param_names)

        file_call_targets, call_stmt_targets = self._collect_file_call_targets(
            h_units, gs, ctx, external_lower)
        (file_id_map, unit_by_name, entry_by_name, impl_type_by_name,
         param_count_by_name) = self._build_indexed_lookups(
            h_units, impl_types, array_result_funcs, ctx.entry_names or set())
        sf_names_by_source, file_callee_types = \
            self._collect_stmt_func_callee_types(h_units, gs)

        # ── Build decls per source file ──
        func_def_file: Dict[str, str] = ctx.func_def_file or {}
        result = self._emit_all_file_fwd_decls(
            h_units, file_id_map, file_call_targets,
            call_stmt_targets, func_def_file,
            all_param_names, h_unit_names, sf_names_by_source,
            struct_names, impl_type_by_name, unit_by_name,
            entry_by_name, alt_return_targets, array_result_funcs,
            file_callee_types, call_arg_counts, param_count_by_name,
            gs, all_units_lower, ctx.module_proc_map or {},
            ctx.bind_c_interface_names or {},
            ctx.bind_c_interface_params or {})

        ctx._external_fwd_decls = result
        return PassResult.success(input_data)

    @staticmethod
    def _resolve_ret_type(name: str, sym, impl_type_by_name: dict,
                          unit_by_name: dict, entry_by_name: set,
                          alt_return_targets: Set[str] = None,
                          array_result_funcs: Set[str] = None,
                          caller_cpp_type=None) -> str:
        """Determine the C++ return type for a function name.

        All lookups are O(1) dict/set probes against prebuilt indexes
        (no linear scans).  ``caller_cpp_type`` (the calling unit's own
        declaration of *name*) takes precedence over the global-scope
        symbol: the unit's declaration is authoritative for the call.
        """
        # 0) Array-valued function → hidden-parameter ABI → void
        if array_result_funcs and name in array_result_funcs:
            return "void"

        # 0b) Caller unit-scope declaration (unit scope is authoritative)
        if caller_cpp_type is not None and not is_void_cpp_type(caller_cpp_type):
            ret = ForwardDeclPass._cpp_type_ret_name(caller_cpp_type)
            if ret is not None:
                return ret

        # 1) From HirSymbol.cpp_type
        if sym and not is_void_cpp_type(sym.cpp_type):
            ret = ForwardDeclPass._cpp_type_ret_name(sym.cpp_type)
            if ret is not None:
                return ret

        # 2) SUBROUTINE (with or without alternate returns)
        hu = unit_by_name.get(name)
        if hu is not None and hu.kind == HirUnitKind.SUBROUTINE:
            if any(hp.is_alternate_return for hp in hu.params):
                return F2C_INTEGER_CTOR
            return "void"  # Regular subroutine → void

        # 3) SUBROUTINE ENTRY → void
        if name in entry_by_name:
            return "void"

        # 3b) Cross-file call target with alternate returns (detected from call sites)
        if alt_return_targets and name in alt_return_targets:
            return F2C_INTEGER_CTOR

        # 4) From implicit_types
        ct = impl_type_by_name.get(name)
        if ct is not None and hasattr(ct, 'name') and ct.name:
            return ct.name

        # 5) Default IMPLICIT typing (per-unit rules already applied to gs).
        return default_implicit_type_name(name) if name else F2C_REAL_CTOR

    @staticmethod
    def _cpp_type_ret_name(cpp_type) -> Optional[str]:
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
    def _collect_alt_return_targets(hu, result: Set[str]) -> None:
        """Collect names of call targets that have alternate return labels."""
        from src.hir.nodes import HirCall
        def _scan(n) -> None:
            if isinstance(n, HirCall) and n.alt_return_labels:
                result.add(n.name.lower())
            if hasattr(n, 'args'):
                for a in n.args:
                    _scan(a.expr if hasattr(a, 'expr') else a)
            if hasattr(n, 'body') and isinstance(n.body, list):
                for s in n.body: _scan(s)
            if hasattr(n, 'then_body') and isinstance(n.then_body, list):
                for s in n.then_body: _scan(s)
            if hasattr(n, 'else_body') and isinstance(n.else_body, list):
                for s in n.else_body: _scan(s)
            if hasattr(n, 'else_if_blocks') and isinstance(n.else_if_blocks, list):
                for s in n.else_if_blocks: _scan(s)
            if hasattr(n, 'target'): _scan(n.target)
            if hasattr(n, 'value'): _scan(n.value)
            if hasattr(n, 'start'): _scan(n.start)
            if hasattr(n, 'end'): _scan(n.end)
            # Expression children (HirBinaryOp.left/right, HirUnaryOp.operand,
            # subscripts, substring bounds, member target) — a call nested
            # inside an expression must be visited too.
            if hasattr(n, 'left'): _scan(n.left)
            if hasattr(n, 'right'): _scan(n.right)
            if hasattr(n, 'operand'): _scan(n.operand)
            if hasattr(n, 'step'): _scan(n.step)
            if hasattr(n, 'base'): _scan(n.base)
            if hasattr(n, 'indices') and isinstance(n.indices, list):
                for s in n.indices: _scan(s)
            if hasattr(n, 'elements') and isinstance(n.elements, list):
                for s in n.elements: _scan(s)
        for body in ForwardDeclPass._unit_bodies(hu):
            for s in body:
                _scan(s)

    @staticmethod
    def _count_call_args(hu, result: dict, gs=None) -> None:
        """Count max call args per function name, including hidden CHARACTER lengths.

        Reuses the ABI classification CallABIClassifierPass wrote onto
        ``HirCallArg.arg_abi`` (single authority): a ``char_star`` /
        ``char_star_null`` actual — or a whole CHARACTER array actual
        classified ``array`` with a positive ``char_len`` (element
        length) — carries one hidden CHARACTER length slot at the call
        site, so the fallback declaration must reserve it.  Counting
        here must NOT re-derive that classification from the symbol
        table.  *gs* (optional) filters array-element references
        modeled as HirFunctionCall (same disambiguation as
        ``hir_utils.collect_func_calls``).
        """
        from src.hir.nodes import HirCall, HirFunctionCall

        def _scan(n) -> None:
            if isinstance(n, (HirCall, HirFunctionCall)):
                nm = n.name.lower()
                if isinstance(n, HirFunctionCall) and gs is not None:
                    _sym = gs.get(nm)
                    if _sym is not None and _sym.is_array:
                        return  # array element disguised as a call
                cnt = len(n.args) + sum(
                    1 for a in n.args
                    if getattr(a, 'arg_abi', '') in ("char_star", "char_star_null")
                    or (getattr(a, 'arg_abi', '') == "array"
                        and getattr(a, 'char_len', 0) > 0))
                if nm not in result or cnt > result[nm]:
                    result[nm] = cnt
            if hasattr(n, 'args'):
                for a in n.args:
                    _scan(a.expr if hasattr(a, 'expr') else a)
            if hasattr(n, 'body') and isinstance(n.body, list):
                for s in n.body: _scan(s)
            if hasattr(n, 'then_body') and isinstance(n.then_body, list):
                for s in n.then_body: _scan(s)
            if hasattr(n, 'else_body') and isinstance(n.else_body, list):
                for s in n.else_body: _scan(s)
            if hasattr(n, 'else_if_blocks') and isinstance(n.else_if_blocks, list):
                for s in n.else_if_blocks: _scan(s)
            if hasattr(n, 'target'): _scan(n.target)
            if hasattr(n, 'value'): _scan(n.value)
            if hasattr(n, 'start'): _scan(n.start)
            if hasattr(n, 'end'): _scan(n.end)
            # Expression children (HirBinaryOp.left/right, HirUnaryOp.operand,
            # subscripts, substring bounds, member target) — a call nested
            # inside an expression must be visited too, so the fallback
            # declaration reserves its hidden CHARACTER length slots.
            if hasattr(n, 'left'): _scan(n.left)
            if hasattr(n, 'right'): _scan(n.right)
            if hasattr(n, 'operand'): _scan(n.operand)
            if hasattr(n, 'step'): _scan(n.step)
            if hasattr(n, 'base'): _scan(n.base)
            if hasattr(n, 'indices') and isinstance(n.indices, list):
                for s in n.indices: _scan(s)
            if hasattr(n, 'elements') and isinstance(n.elements, list):
                for s in n.elements: _scan(s)
        for body in ForwardDeclPass._unit_bodies(hu):
            for s in body:
                _scan(s)
