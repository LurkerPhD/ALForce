"""
HIR → CppIR lowering pass.

Takes the parse_result dict (with ctx fully populated by prior passes)
and produces CppTranslationUnit objects ready for the emitter.

Direct HIR lowering (``_lower_hir_units``) converts typed HIR
nodes directly to CppIR using ``src.lowering.*`` modules.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any, Set
import sys, os, re

from src.passes.infrastructure import Pass, PassContext, PassResult, is_void_cpp_type
from src.diagnostics import DiagnosticCollector, SourceLocation
from src.cpp_ir.nodes import (CppTranslationUnit, CppExternBlock,
    CppFunction, CppParam, CppStatement, CppVarDecl, CppExprStmt,
    CppCompound, CppFor, CppWhile, CppIf, CppGoto, CppReturn, CppGlobalVar,
    CppCommonBlock, CppStructDef, CppLabel, CppSwitch, CppCase)
from src.cpp_ir.cpp_types import (CppFundamentalType, CppType,
    CppArrayType, CppStringType, CppNamedType)
from src.cpp_ir.expressions import CppRawExpr
from src.abi.mangle import safe_ident as _safe_ident


class LowerToCppIRPass(Pass):
    """Lower parse_result → CppIR via transformer delegation.

    Input:  parse_result dict (from prior passes, with ctx populated)
    Output: (parse_result, List[CppTranslationUnit]) — both kept for emitter
    """

    name = "lower-to-cppir"
    description = "Lower Fortran AST to CppIR via transformer"
    input_type = dict
    output_type = dict  # returns {parse_result, cpp_units, shared_headers, errors}

    def __init__(self):
        self._dc = DiagnosticCollector()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()

        # ── Direct HIR lowering (ONLY path) ──
        hir_units = getattr(ctx, 'hir_units', None)
        if not hir_units:
            self._dc.error("E040", "No HIR units available — cannot lower",
                           SourceLocation(file="<pipeline>"))
            ctx._cpp_units = []
            ctx._shared_headers = {}
            ctx._lower_errors = [("<pipeline>", "No HIR units")]
            return PassResult.success(input_data)

        cpp_units, errors = self._lower_hir_units(ctx, input_data)

        if errors:
            for sp, err in errors:
                self._dc.error("E030", f"Lowering failed for {sp}: {err}",
                               SourceLocation(file=sp))

        # ── Shared headers (COMMON blocks) ──
        from src.cpp_ir.emitter import CppEmitter
        all_cbs = []
        for tu in cpp_units:
            for cb in tu.common_blocks:
                if hasattr(cb, 'cpp_name'):
                    all_cbs.append(cb)
        shared = {}
        if all_cbs:
            emitter = CppEmitter()
            seen = set()
            uq = []
            for cb in all_cbs:
                if cb.cpp_name not in seen:
                    seen.add(cb.cpp_name)
                    uq.append(cb)
            shared["common_blocks.h"] = emitter.emit_common_blocks_header(uq)
            shared["common_blocks.cpp"] = emitter.emit_common_blocks_source(uq)

        ctx._cpp_units = cpp_units
        ctx._shared_headers = shared
        ctx._lower_errors = errors
        return PassResult.success(input_data)

    # ── Path 1: Direct HIR lowering ──────────────────────────────────

    def _lower_hir_units(self, ctx: PassContext, input_data: dict
                         ) -> tuple:  # (List[CppTranslationUnit], errors)
        """Lower HIR units directly to CppIR, bypassing the transformer."""
        from src.cpp_ir.validation import validate_translation_unit
        from src.hir.nodes import (HirUnit, HirUnitKind, HirStmt,
            HirAssignment, HirCall, HirIf, HirDoLoop, HirGoto,
            HirReturn, HirStop, HirContinue, HirDeclaration, HirIoStmt,
            HirArithmeticIf, HirExit, HirCycle, HirSelectCase,
            HirFunctionCall)

        cpp_units: List[CppTranslationUnit] = []
        errors = []

        # Build set of all unit names for EXTERNAL detection
        h_units = getattr(ctx, 'hir_units', [])
        self._all_hir_units = h_units
        self._all_unit_names = {hu.name.lower() for hu in h_units if hu.name}
        # Track which units are functions (return values) vs subroutines
        self._all_func_names = {hu.name.lower() for hu in h_units
                                if hu.name and hu.kind == HirUnitKind.FUNCTION}
        # Also add ENTRY point names
        for hu in h_units:
            for entry in getattr(hu, 'entries', []):
                self._all_unit_names.add(entry.name.lower())
        # Also add EXTERNAL-declared function names (but not function pointer params)
        # Only those defined in other units (not function parameters)
        all_param_names = set()
        for hu in h_units:
            for hp in hu.params:
                all_param_names.add(hp.name.lower())
        gs = getattr(ctx, 'global_symbols', {})
        for name, sym in gs.items():
            if getattr(sym, 'is_external', False) and name not in all_param_names:
                self._all_unit_names.add(name)
        # Remove intrinsic subroutine names from all_unit_names
        # Only if not already defined as a user subroutine in this compilation unit
        for intrinsic in ('flush',):
            if intrinsic not in {hu.name.lower() for hu in h_units if hu.name}:
                self._all_unit_names.discard(intrinsic)

        # Group units by source file
        file_units: Dict[str, List[HirUnit]] = {}
        for hu in h_units:
            sf = hu.source_file or "_unknown_"
            file_units.setdefault(sf, []).append(hu)

        # Pre-collect all call targets across all HIR units for fwd decl detection
        self._all_call_targets: Set[str] = set()
        for hu in h_units:
            for s in hu.body:
                nm = type(s).__name__
                if nm == 'HirCall' and hasattr(s, 'name'):
                    self._all_call_targets.add(s.name.lower())
                self._collect_func_calls(s, self._all_call_targets)

        for source_path, units in file_units.items():
            base = os.path.splitext(os.path.basename(source_path))[0]

            # ── Map file_id → source_path from parse_result ──
            file_id_map = {}
            for finfo in input_data.get("files", []):
                file_id_map[finfo.get("source_path", "")] = finfo.get("id", "")
            file_id = file_id_map.get(source_path, "")

            extern_blocks = []
            global_vars = []
            common_refs = []
            includes = list(getattr(ctx, 'file_includes', {}).get(file_id, {}).get('includes', []))
            forward_decls = list(getattr(ctx, 'file_includes', {}).get(file_id, {}).get('forward_decls', []))
            # Add common_blocks.h if this file has COMMON blocks
            local_commons_all = list(getattr(ctx, 'common_blocks_ir', []) or [])
            if local_commons_all and '"common_blocks.h"' not in includes:
                includes.append('"common_blocks.h"')
            struct_defs = []
            file_level_static_vars: List[CppGlobalVar] = []

            for hu in units:
                try:
                    # Get EQUIVALENCE groups for this unit
                    equiv_groups = []
                    eq_map = getattr(ctx, 'equiv_groups', {}) or {}
                    for (fid, uname), groups in eq_map.items():
                        if fid == file_id and uname.lower() == hu.name.lower():
                            equiv_groups = groups
                            break

                    # Get COMMON blocks (CppCommonBlock objects from CommonLoweringPass)
                    local_commons = list(getattr(ctx, 'common_blocks_ir', []) or [])

                    funcs = self._lower_hir_unit_full(hu, ctx, equiv_groups, local_commons, file_level_static_vars, file_id, source_path)
                    if not funcs:
                        continue
                    for func in funcs:
                        block = CppExternBlock(functions=[func])
                        extern_blocks.append(block)
                except Exception as e:
                    errors.append((source_path, f"HIR lowering: {e}"))
                    import traceback
                    traceback.print_exc()
                    continue

            if not extern_blocks:
                errors.append((source_path, "HIR lowering produced no functions"))
                continue

            # Build forward declarations from all generated functions
            from src.abi.calling import param_void_ptr_name
            seen_fwd = set()
            seen_fwd_names = set()  # track function names for dedup
            for block in extern_blocks:
                for func in block.functions:
                    if func.name == "main":
                        continue
                    sig = self._build_fwd_decl(func, param_void_ptr_name)
                    if sig and sig not in seen_fwd:
                        forward_decls.append(sig)
                        seen_fwd.add(sig)
                        # Extract function name for dedup (e.g. "F2C_ABI_PROC(show)" from "void F2C_ABI_PROC(show)(...);")
                        fname = sig.split('(')[0].strip().split()[-1] if '(' in sig else ''
                        if fname:
                            seen_fwd_names.add(fname)

            # Pre-computed external/cross-file forward decls (from ForwardDeclPass)
            curr_source_normalized = os.path.normpath(source_path)
            ext_decls = getattr(ctx, '_external_fwd_decls', {}).get(curr_source_normalized, [])
            for decl in ext_decls:
                if decl not in seen_fwd:
                    # Also dedup by function name (ForwardDeclPass generates all-void* signatures
                    # which differ from the correctly-typed signatures from _build_fwd_decl)
                    decl_fname = decl.split('(')[0].strip().split()[-1] if '(' in decl else ''
                    if decl_fname and decl_fname in seen_fwd_names:
                        continue
                    forward_decls.append(decl)
                    seen_fwd.add(decl)

            # ENTRY shared statics (PARAMETERs emitted locally, not globally)
            global_vars.extend(file_level_static_vars)

            # COMMON block refs
            for cb in local_commons:
                common_refs.append(cb)

            tu = CppTranslationUnit(
                source_path=source_path, header_name=f"{base}.h",
                compiler=ctx.fortran_compiler,
                includes=includes, extern_c_blocks=extern_blocks,
                global_vars=global_vars, common_blocks=common_refs,
                forward_decls=forward_decls, struct_defs=struct_defs,
            )
            try:
                validate_translation_unit(tu)
            except Exception as ve:
                self._dc.warning("W020", f"IR validation: {ve}",
                                 SourceLocation(file=source_path))
            cpp_units.append(tu)

        return cpp_units, errors

    def _lower_hir_unit_full(self, hu, ctx: PassContext,
                             equiv_groups: List[list],
                             common_blocks: List[CppCommonBlock],
                             file_static_vars: List[CppGlobalVar],
                             file_id: str = "",
                             source_path: str = "",
                             ) -> List[CppFunction]:
        """Convert a HirUnit to one or more CppFunctions.

        Handles EQUIVALENCE aliases, COMMON refs, and ENTRY points.
        Returns a list of CppFunctions (multiple if unit has ENTRY points).
        """
        from src.hir.nodes import (HirUnitKind, HirEntry)
        from src.cpp_ir.cpp_types import CppArrayType as _CppArrType

        is_func = hu.kind == HirUnitKind.FUNCTION
        is_prog = hu.kind == HirUnitKind.PROGRAM
        name = hu.name.lower() if hu.name else "unnamed"
        declared: Dict[str, CppType] = {}

        # Make global symbols available to _hir_expr_str for type-aware lowering
        self._global_symbols = getattr(ctx, 'global_symbols', {})
        # Statement function names — pre-computed by StatementFunctionPass (Pass layer)
        self._stmt_func_names: set = getattr(ctx, 'stmt_func_names', set()).copy()
        self._current_unit_name = hu.name.lower() if hu.name else ""
        self._current_unit_params = {hp.name.lower() for hp in hu.params}
        self._current_entry_names = {e.name.lower() for e in hu.entries}
        self._current_hu = hu

        # Pre-load flow analysis for this unit (from FlowAnalysisPass)
        flow_info_all = getattr(ctx, 'flow_info', {}) or {}
        self._unit_flow = flow_info_all.get(name)
        # Build quick lookup: (var_name, terminal_label) → DoLoopFlowInfo
        self._do_flow_by_key: dict = {}
        self._shared_terminal_labels: set = set()
        if self._unit_flow:
            for dl in self._unit_flow.do_loops:
                key = (dl.var_name, dl.terminal_label)
                self._do_flow_by_key[key] = dl
                if dl.is_shared_terminal and dl.terminal_label:
                    self._shared_terminal_labels.add(dl.terminal_label)

        # ── Pre-populate function params → don't re-declare them ──

        # ── Pre-populate function params → don't re-declare them ──
        for hp in hu.params:
            declared[hp.name.lower()] = CppFundamentalType("void", 0)

        # Collect call target names (for EXTERNAL detection)
        call_target_names = set()
        for s in hu.body:
            nm = type(s).__name__
            if nm == 'HirCall' and hasattr(s, 'name'):
                call_target_names.add(s.name.lower())
            # Check all body items for embedded HirFunctionCall
            self._collect_func_calls(s, call_target_names)
        # Store as instance attr for use in downstream processing
        pass  # call targets now stored in _all_call_targets at file level

        # ── Pre-populate declared from global_symbols (single source for types) ──
        gs = getattr(ctx, 'global_symbols', {})
        implicit_types = getattr(ctx, 'implicit_types', {}) or {}
        unit_implicit = implicit_types.get((file_id, hu.name), {})
        for vname in unit_implicit:
            if vname.lower() not in declared:
                gs_sym = gs.get(vname.lower())
                if gs_sym and not is_void_cpp_type(gs_sym.cpp_type):
                    declared[vname.lower()] = gs_sym.cpp_type

        # ── Lower body ──
        # For units with ENTRY points, the main function body includes ALL code
        # (not trimmed) so labels jumped to from the main entry are defined.
        main_body = hu.body

        body = self._lower_hir_body(main_body, hu, ctx, declared)

        # If unit has ENTRY points, trim main body to before the first entry
        # (now done above at HIR level before lowering)

        # Deduplicate CppVarDecls: PARAMETER wins over previous declarations.
        seen_var_decls = set()
        deduped_body = []
        for s in body:
            if isinstance(s, CppVarDecl) and s.name.lower() in seen_var_decls:
                continue  # skip duplicate
            if isinstance(s, CppVarDecl):
                seen_var_decls.add(s.name.lower())
            deduped_body.append(s)
        body = deduped_body

        # Remove param variable declarations from body (emitter's void* deref block handles them)
        param_names = {hp.name.lower() for hp in hu.params}
        body = [s for s in body
                if not (isinstance(s, CppVarDecl) and s.name.lower() in param_names)]

        # Remove CppVarDecl for statement function names (they are emitted as lambdas)
        stmt_func_names = getattr(self, '_stmt_func_names', set())
        if stmt_func_names:
            body = [s for s in body
                    if not (isinstance(s, CppVarDecl) and s.name.lower() in stmt_func_names)]

        # Add return variable if this is a function (mangled name: fun_)
        if is_func:
            ret_var_name = f"{name}_"
            # Check if ret_var_name collides with the function's mangled name
            # (e.g., function 'fun' → mangled name 'fun_', return var also 'fun_').
            # Append '_ret' suffix to disambiguate.
            from src.abi.mangle import safe_ident as _si
            func_mangled = f"F2C_ABI_PROC({name})"
            if is_func and ret_var_name == name + "_":
                # The return variable name collides with the function's mangled
                # C name (fun_ = fun_). Avoid by prepending return prefix.
                ret_var_name = f"_ret_{name}_"
            ret_type = hu.return_type if hu.return_type and not is_void_cpp_type(hu.return_type) else CppFundamentalType("void", 0)
            # Check if body already has a CppVarDecl for the return var with mangled name
            has_ret_decl = any(isinstance(s, CppVarDecl) and s.name == ret_var_name for s in body)
            if not has_ret_decl:
                body.insert(0, CppVarDecl(name=ret_var_name, type=ret_type))
            # Also declare ENTRY return variables (for shared trailing body code)
            if hu.entries:
                for entry in hu.entries:
                    entry_ret_name = f"{entry.name.lower()}_"
                    has_entry_ret = any(isinstance(s, CppVarDecl) and s.name == entry_ret_name for s in body)
                    if not has_entry_ret:
                        body.insert(0, CppVarDecl(name=entry_ret_name, type=ret_type))

        # Inject declarations for implicit vars that were not explicitly declared
        implicit_decls = self._build_implicit_decls(unit_implicit, hu.body, body, ctx)
        body = implicit_decls + body

        # Add declarations for vars whose safe_ident differs from their declared name
        # (e.g., C++ keyword 'int' → 'int_') — these were skipped by _lower_hir_decl
        # Check global_symbols for vars that need safe-name declarations.
        # Exclude function params (handled by void* deref block) and COMMON members.
        param_names_set = {hp.name.lower() for hp in hu.params}
        common_names_set = set()
        for cb in common_blocks:
            if hasattr(cb, 'members'):
                for m in cb.members:
                    if hasattr(m, 'name') and m.name:
                        common_names_set.add(m.name.lower())
        skip_names = param_names_set | common_names_set
        for vname, gs_sym in gs.items():
            if not gs_sym:
                continue
            if vname in skip_names:
                continue
            if getattr(gs_sym, 'is_external', False):
                continue  # EXTERNAL functions — not local variables
            safe_name = _safe_ident(vname)
            # Skip if the variable (or its safe version) is a known function
            all_names = getattr(self, '_all_unit_names', set())
            if vname in all_names or safe_name in all_names:
                continue
            if safe_name != vname:
                already_in_body = any(isinstance(s, CppVarDecl) and s.name.lower() == safe_name.lower() for s in body)
                if not already_in_body and not is_void_cpp_type(gs_sym.cpp_type):
                    body.insert(0, CppVarDecl(name=safe_name, type=gs_sym.cpp_type, init="{0}"))

        # ── If unit has ENTRY points, hoist SAVE-d variables to file statics ──
        shared_var_names: set = set()
        if hu.entries:
            # Collect entry param names
            entry_param_names = set()
            for entry in hu.entries:
                for hp in entry.params:
                    entry_param_names.add(hp.name.lower())
            # Hoist only SAVE-d variables (shared across all entries) to file scope
            for vname, cpp_type in declared.items():
                if vname in entry_param_names:
                    continue
                # Check if this is a SAVE'd variable via global_symbols
                gs = getattr(ctx, 'global_symbols', {})
                gs_sym = gs.get(vname)
                if not (gs_sym and getattr(gs_sym, 'is_save', False)):
                    continue
                safe_vname = _safe_ident(vname)
                shared_var_names.add(safe_vname)
                if cpp_type and hasattr(cpp_type, 'extents') and cpp_type.extents:
                    pass
                file_static_vars.append(CppGlobalVar(
                    name=safe_vname, type=cpp_type,
                    is_static=True, init="{0}",
                ))
            # Remove shared var declarations from main body
            body = [s for s in body
                    if not (isinstance(s, CppVarDecl) and s.name.lower() in shared_var_names)]

        # ── EQUIVALENCE aliases ──
        if equiv_groups:
            from src.lowering.equiv import emit_equiv_aliases
            class _SymtabWrapper:
                __slots__ = ('_d',)
                def __init__(self, d): self._d = d
                def lookup(self, name): return self._d.get(name)
            symtab = _SymtabWrapper(ctx.global_symbols)
            emit_equiv_aliases(body, equiv_groups, declared,
                               symtab=symtab, int_width=ctx.int_width)

        # ── COMMON refs (filter to only blocks this unit references) ──
        unit_declared_names = {vname.lower() for vname in declared}
        for s in hu.body:
            if hasattr(s, 'variables'):
                for v in s.variables:
                    unit_declared_names.add(v.name.lower())
        common_body, unit_commons, safe_comm_names = self._build_common_bindings(
            common_blocks, unit_declared_names, param_names)

        # Remove body-declared CppVarDecls that overlap with COMMON member names
        # (COMMON section already declares them)
        body = [s for s in body
                if not (isinstance(s, CppVarDecl) and s.name.lower() in (safe_comm_names - param_names))]
        body = common_body + body

        if not is_prog:
            local_data_inits = getattr(ctx, '_local_data_inits', {}) or {}
            if local_data_inits:
                new_body = []
                for s in body:
                    if isinstance(s, CppVarDecl) and s.name.lower() in local_data_inits:
                        # Check if this is a COMMON member (common_ref or CppArrayType)
                        is_commontype = isinstance(s.type, CppNamedType) and 'common_ref' in s.type.name
                        if is_commontype or isinstance(s.type, _CppArrType):
                            # COMMON members can't be init'd with DATA values directly
                            new_body.append(s)
                            new_body.append(CppExprStmt(expr_obj=CppRawExpr(
                                text=f"{s.name} = {local_data_inits[s.name.lower()]}")))
                        else:
                            s.is_static = True
                            s.init = local_data_inits[s.name.lower()]
                            new_body.append(s)
                    elif isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'text'):
                        # Only skip simple `name = literal;` (DATA assignments)
                        text = s.expr_obj.text.strip().rstrip(';')
                        m = re.match(r'^(\w+)\s*=\s*([^(\s][^,;]*)$', text)
                        if m and m.group(1).lower() in local_data_inits:
                            # Verify value matches DATA init to avoid removing arithmetic
                            if m.group(2).strip() == local_data_inits[m.group(1).lower()]:
                                continue
                        new_body.append(s)
                    else:
                        new_body.append(s)
                body = new_body

        # ── Parameters (hp.cpp_type + is_assumed_char pre-resolved by prior passes) ──
        params = []
        for i, hp in enumerate(hu.params):
            cpp_type = hp.cpp_type or CppFundamentalType("void", 0)
            is_ac = hp.is_assumed_char
            params.append(CppParam(name=hp.name.lower(), type=cpp_type,
                                   is_void_ptr=True,
                                   is_assumed_char=is_ac))
            if is_ac:
                # Hidden CHARACTER length parameter (after the void*)
                params.append(CppParam(
                    name=f"_f2c_len_{hp.name.lower()}",
                    type=CppFundamentalType("f2c_len", 4),
                    is_void_ptr=False, is_assumed_char=False))

        # Set default values for trailing char len params (not all callers pass them)
        for pi in range(len(params) - 1, -1, -1):
            if params[pi].name.startswith("_f2c_len_"):
                params[pi].default_value = "-1"
            else:
                break  # stop at first non-char-len param from the right

        # ── Pad parameters to match max call args ──
        call_counts = getattr(ctx, 'call_arg_counts', {}) or {}
        max_args = call_counts.get(name, -1)
        if max_args > len(params):
            for pi in range(len(params), max_args):
                params.append(CppParam(
                    name=f"_extra_{pi}",
                    type=CppFundamentalType("void", 0),
                    is_void_ptr=True))

        ret_type = hu.return_type if is_func and hu.return_type and not is_void_cpp_type(hu.return_type) else CppFundamentalType("void", 0)

        func_name = "main" if is_prog else (
            f"{name}_" if is_func else f"F2C_ABI_PROC({name})")
        if is_prog:
            ret_type = CppFundamentalType("int", 4)

        # Add trailing return for functions (auto-generated by emitter
        # would use func.name which collides with the return variable name
        # when function name == return variable name).
        if is_func:
            body.append(CppReturn(value=f"_ret_{name}_"))

        functions = [CppFunction(
            name=func_name,
            return_type=ret_type,
            params=params,
            body=body,
        )]

        # ── ENTRY points ──
        if hu.entries:
            for entry in hu.entries:
                entry_func = self._lower_hir_entry(hu, entry, ctx, declared,
                                                   common_blocks, equiv_groups,
                                                   file_static_vars, file_id)
                if entry_func:
                    functions.append(entry_func)

        return functions

    def _lower_hir_entry(self, hu, entry, ctx: PassContext,
                         declared: Dict[str, CppType],
                         common_blocks: List[CppCommonBlock],
                         equiv_groups: List[list],
                         file_static_vars: List[CppGlobalVar],
                         file_id: str = ""
                         ) -> Optional[CppFunction]:
        """Lower a single ENTRY point to CppFunction."""
        from src.hir.nodes import HirEntry, HirUnitKind, HirDeclaration, HirGoto, HirArithmeticIf

        ename = entry.name.lower()
        body_index = entry.body_index

        # Determine if parent is a function and get return type
        is_func = hu.kind == HirUnitKind.FUNCTION
        ret_type = hu.return_type if is_func and hu.return_type else None
        if ret_type is None and is_func:
            # Try to resolve return type from global_symbols (for ENTRY points in FUNCTIONS)
            gs = getattr(ctx, 'global_symbols', {})
            parent_gs = gs.get(hu.name.lower())
            if parent_gs and not is_void_cpp_type(parent_gs.cpp_type):
                ret_type = parent_gs.cpp_type
            else:
                ret_type = CppFundamentalType("void", 0)
        if ret_type is None:
            ret_type = CppFundamentalType("void", 0)
        if is_func:
            # Verify return type from global_symbols
            gs = getattr(ctx, 'global_symbols', {})
            gs_sym = gs.get(ename)
            if gs_sym and gs_sym.cpp_type:
                ret_type = gs_sym.cpp_type

        # Entry params
        entry_params = []
        for hp in entry.params:
            pname = hp.name.lower()
            # Try to resolve type from global_symbols
            gs = getattr(ctx, 'global_symbols', {})
            gs_sym = gs.get(pname)
            if gs_sym and gs_sym.cpp_type:
                ptype = gs_sym.cpp_type
                # If the symbol is an array, create array type
                if gs_sym.is_array and gs_sym.dimensions:
                    elem = gs_sym.cpp_type
                    if not isinstance(elem, CppArrayType):
                        extents = [str(d.upper) if d.upper else "1" for d in gs_sym.dimensions]
                        ptype = CppArrayType(element_type=elem, extents=extents)
            else:
                # Implicit typing: I-N → INTEGER, others → REAL
                first = pname[0] if pname else 'i'
                type_name = "f2c_integer" if first in 'ijklmn' else "f2c_real"
                ptype = CppFundamentalType(type_name, ctx.int_width if first in 'ijklmn' else ctx.real_width)
            entry_params.append(CppParam(name=pname, type=ptype,
                                         is_void_ptr=True))

        # Pad ENTRY parameters to match max call args (handles Fortran calls
        # that pass more args than the ENTRY declares — e.g. ENTRY MSGUNI
        # called as CALL MSGUNI(L) where MSGUNI has 0 declared params).
        call_counts = getattr(ctx, 'call_arg_counts', {}) or {}
        max_entry_args = call_counts.get(ename, -1)
        if max_entry_args > len(entry_params):
            for pi in range(len(entry_params), max_entry_args):
                entry_params.append(CppParam(
                    name=f"_extra_{pi}",
                    type=CppFundamentalType("void", 0),
                    is_void_ptr=True))

        # Lower body from entry point onward
        entry_body: List[CppStatement] = []
        entry_declared: Dict[str, CppType] = dict(declared)
        # Set current entry return name so RETURN uses entry name not parent name
        saved_entry_return = getattr(self, '_current_entry_return_name', '')
        self._current_entry_return_name = ename
        if body_index < 0 or body_index >= len(hu.body):
            body_index = len(hu.body)  # empty body — end without adding anything
        for i in range(body_index, len(hu.body)):
            stmt = hu.body[i]
            result = self._lower_hir_stmt(stmt, hu, ctx, entry_declared)
            if result:
                if isinstance(result, list):
                    entry_body.extend(result)
                else:
                    entry_body.append(result)

        # Inject implicit variable declarations for entry body
        implicit_types = getattr(ctx, 'implicit_types', {}) or {}
        unit_implicit = implicit_types.get((file_id, hu.name), {})
        existing_var_names = {s.name.lower() for s in entry_body if isinstance(s, CppVarDecl)}

        # Inherit HirDeclaration statements from before entry point (handles arrays properly)
        inherited_decls = []
        inherited_declared: Dict[str, CppType] = {}
        common_names = {m.name.lower() for cb in common_blocks
                        if hasattr(cb, 'members')
                        for m in cb.members if hasattr(m, 'name') and m.name}
        entry_param_names = {hp.name.lower() for hp in entry.params}
        # Also include parent unit params (they may be referenced in shared entry code)
        parent_param_names = {hp.name.lower() for hp in hu.params}
        skip_names = common_names | entry_param_names
        # Also filter out param names from COMMON member sets  
        for i in range(0, body_index):
            stmt = hu.body[i]
            if isinstance(stmt, HirDeclaration):
                # Save and temporarily clear _current_unit_params to allow parent
                # params to be declared as local vars in entry context
                saved_params = getattr(self, '_current_unit_params', set())
                self._current_unit_params = set()
                r = self._lower_hir_decl(stmt, ctx, inherited_declared)
                self._current_unit_params = saved_params
                if r:
                    for d in r:
                        if isinstance(d, CppVarDecl) and d.name.lower() not in existing_var_names and d.name.lower() not in skip_names:
                            inherited_decls.append(d)
                            existing_var_names.add(d.name.lower())

        # Implicit typing vars not already covered by inherited declarations
        entry_implicit_decls: List[CppStatement] = []
        entry_param_names_lower = {hp.name.lower() for hp in entry.params}
        parent_func_name = hu.name.lower() if is_func else ""
        gs = getattr(ctx, 'global_symbols', {})
        for vname in unit_implicit:
            if vname.lower() not in existing_var_names and vname.lower() not in entry_param_names_lower:
                gs_sym = gs.get(vname.lower())
                cpp_type = gs_sym.cpp_type if gs_sym else None
                if is_void_cpp_type(cpp_type):
                    continue
                if gs_sym and gs_sym.is_array and gs_sym.dimensions:
                    from src.cpp_ir.cpp_types import CppArrayType as CArrType
                    extents = [str(d.upper) if d.upper and d.upper > 0 else "0" for d in gs_sym.dimensions]
                    arr_type = CArrType(element_type=cpp_type, extents=extents)
                    entry_implicit_decls.append(CppVarDecl(
                        name=_safe_ident(vname.lower()),
                        type=arr_type,
                    ))
                else:
                    entry_implicit_decls.append(CppVarDecl(
                        name=_safe_ident(vname.lower()),
                        type=cpp_type,
                        init="{0}",
                    ))
                existing_var_names.add(vname.lower())
        # Add parent function's return variable as local for the entry function
        # (shared trailing body may reference parent's return var, e.g., F1 = 4)
        if is_func and parent_func_name:
            parent_ret_name = f"{parent_func_name}_"
            if parent_ret_name not in existing_var_names:
                entry_implicit_decls.append(CppVarDecl(
                    name=parent_ret_name,
                    type=ret_type,
                    init="{0}",
                ))
                existing_var_names.add(parent_ret_name)

        # Inherit parent params as local variables if not declared as entry params
        # (e.g., ENTRY ENT with no params shares body that references parent's N, M, A)
        for hp in hu.params:
            pname = hp.name.lower()
            if pname in skip_names or pname in existing_var_names:
                continue
            # Resolve type
            ptype = hp.cpp_type
            if ptype is None or (hasattr(ptype, 'name') and ptype.name == 'void'):
                gs = getattr(ctx, 'global_symbols', {})
                gs_sym = gs.get(pname)
                if gs_sym and gs_sym.cpp_type:
                    ptype = gs_sym.cpp_type
                else:
                    first = pname[0] if pname else 'i'
                    type_name = "f2c_integer" if first in 'ijklmn' else "f2c_real"
                    ptype = CppFundamentalType(type_name, ctx.int_width if first in 'ijklmn' else ctx.real_width)
            entry_implicit_decls.append(CppVarDecl(
                name=_safe_ident(pname),
                type=ptype,
                init="{0}",
            ))
            existing_var_names.add(pname)

        # Include label definitions referenced by entry body but defined before body_index
        entry_label_targets = set()
        # Scan entry body for all HirGoto targets
        from src.hir.nodes import HirGoto, HirArithmeticIf
        def _scan_goto_targets(stmts, targets):
            for s in stmts:
                if isinstance(s, HirGoto) and s.target_label:
                    targets.add(s.target_label)
                if isinstance(s, HirArithmeticIf):
                    targets.add(s.neg_label)
                    targets.add(s.zero_label)
                    targets.add(s.pos_label)
                if hasattr(s, 'body') and isinstance(s.body, list):
                    _scan_goto_targets(s.body, targets)
                if hasattr(s, 'then_body') and isinstance(s.then_body, list):
                    _scan_goto_targets(s.then_body, targets)
                if hasattr(s, 'else_body') and isinstance(s.else_body, list):
                    _scan_goto_targets(s.else_body, targets)
        _scan_goto_targets(entry_body, entry_label_targets)
        # Also scan the HIR source body for HirGoto targets
        entry_hir_targets = set()
        for i in range(body_index, len(hu.body)):
            s = hu.body[i]
            if isinstance(s, HirGoto) and s.target_label:
                entry_hir_targets.add(s.target_label)
            if isinstance(s, HirArithmeticIf):
                entry_hir_targets.add(s.neg_label)
                entry_hir_targets.add(s.zero_label)
                entry_hir_targets.add(s.pos_label)
        # Find label definitions in the full parent body that are referenced
        # by entry body but defined before body_index
        label_stmts: List[CppStatement] = []
        all_entry_targets = entry_label_targets | entry_hir_targets
        for i in range(0, body_index):
            stmt = hu.body[i]
            label = getattr(stmt, 'label', 0)
            if label and label in all_entry_targets:
                label_stmts.append(CppLabel(label=label))

        entry_body = inherited_decls + label_stmts + entry_implicit_decls + entry_body

        # Add return variable declaration if function
        if is_func:
            ret_var_name = f"{ename}_"
            has_ret_decl = any(isinstance(s, CppVarDecl) and s.name == ret_var_name for s in entry_body)
            if not has_ret_decl:
                entry_body.insert(0, CppVarDecl(name=ret_var_name, type=ret_type))

        # EQUIVALENCE aliases for entry body
        if equiv_groups:
            from src.lowering.equiv import emit_equiv_aliases
            class _SymtabWrapper2:
                __slots__ = ('_d',)
                def __init__(self, d): self._d = d
                def lookup(self, name): return self._d.get(name)
            symtab = _SymtabWrapper2(ctx.global_symbols)
            emit_equiv_aliases(entry_body, equiv_groups, entry_declared,
                               symtab=symtab, int_width=ctx.int_width)

        # COMMON refs for entry
        common_stmts: List[CppStatement] = []
        entry_cb_bindings: List[str] = []
        # Collect all names already declared (params, inherited, implicit) to avoid conflicts
        common_skip_names = set()
        for s in entry_body:
            if isinstance(s, CppVarDecl) and s.name:
                common_skip_names.add(s.name.lower())
        common_skip_names |= {hp.name.lower() for hp in hu.params}
        common_skip_names |= {hp.name.lower() for hp in entry.params}
        for cb in common_blocks:
            if not (hasattr(cb, 'members') and hasattr(cb, 'cpp_name')):
                continue
            for m in cb.members:
                if not (hasattr(m, 'name') and m.name):
                    continue
                mname = m.name.lower()
                if mname in common_skip_names:
                    entry_cb_bindings.append(mname)
                    continue
                if m.is_array and m.array_extents:
                    from src.cpp_ir.cpp_types import CppArrayType as CArrType
                    elem = m.type if (hasattr(m.type, 'name') and m.type.name) else CppFundamentalType("f2c_integer", 4)
                    common_stmts.append(CppVarDecl(
                        name=_safe_ident(mname), type=CArrType(element_type=elem, extents=list(m.array_extents))))
                else:
                    mt = m.type
                    mt_name = mt.name if hasattr(mt, 'name') else "f2c_integer"
                    common_stmts.append(CppVarDecl(
                        name=_safe_ident(mname), type=CppNamedType(name=f"f2c::common_ref<{mt_name}>"),
                        init="{}"))
                entry_cb_bindings.append(_safe_ident(mname))
            if entry_cb_bindings:
                common_stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=f"F2C_COMMON({cb.cpp_name.rstrip('_')}), {', '.join(entry_cb_bindings)}")))
        entry_body = common_stmts + entry_body

        # Add trailing return statement for non-void functions
        if is_func:
            entry_body.append(CppReturn(value=f"_ret_{ename}_"))

        # Function name convention: ename_ for functions, F2C_ABI_PROC(ename) for subroutines
        # For entries of a FUNCTION parent, the return variable uses entry's name
        # but the function name uses F2C_ABI_PROC to avoid collision with return var
        func_name = f"F2C_ABI_PROC({ename})"

        return CppFunction(
            name=func_name,
            return_type=ret_type,
            params=entry_params,
            body=entry_body,
        )

    def _build_entry_name(self, ename, hu, ctx) -> str:
        """Build the C++ function name for an ENTRY point."""
        from src.hir.nodes import HirUnitKind
        if hu.kind == HirUnitKind.FUNCTION:
            return f"{ename}_"
        return f"F2C_ABI_PROC({ename})"

    def _lower_hir_body(self, body_stmts: list, hu, ctx: PassContext,
                        declared: Dict[str, CppType]) -> List[CppStatement]:
        """Lower a list of HirStmt to CppStatement list."""
        result: List[CppStatement] = []
        for stmt in body_stmts:
            r = self._lower_hir_stmt(stmt, hu, ctx, declared)
            if r:
                if isinstance(r, list):
                    result.extend(r)
                else:
                    result.append(r)
        return result

    def _lower_hir_stmt(self, stmt, hu, ctx: PassContext,
                        declared: Dict[str, CppType]) -> Optional[Any]:
        """Lower a single HirStmt to CppStatement(s)."""
        from src.hir.nodes import (HirAssignment, HirCall, HirIf, HirDoLoop,
            HirGoto, HirReturn, HirStop, HirContinue, HirDeclaration,
            HirIoStmt, HirArithmeticIf, HirSelectCase, HirDataStmt,
            HirAllocate, HirDeallocate, HirUnitKind)

        # Handle labels — dedup driven by flow analysis (shared DO terminals)
        if stmt.label:
            shared_labels = getattr(self, '_shared_terminal_labels', set())
            is_continue = isinstance(stmt, HirContinue)
            # For shared terminals: only emit label on the CONTINUE, skip on DO
            if stmt.label in shared_labels and not is_continue:
                return self._lower_hir_stmt(stmt, hu, ctx, declared)
            from src.hir.nodes import HirFormat
            if isinstance(stmt, HirFormat):
                return None
            lbl_stmt = CppLabel(label=stmt.label)
            inner = self._lower_hir_stmt(stmt, hu, ctx, declared)
            if inner:
                return [lbl_stmt] + (inner if isinstance(inner, list) else [inner])
            return [lbl_stmt]

        if isinstance(stmt, HirDeclaration):
            return self._lower_hir_decl(stmt, ctx, declared)
        elif isinstance(stmt, HirAssignment):
            return self._lower_hir_assign(stmt, ctx)
        elif isinstance(stmt, HirCall):
            return self._lower_hir_call(stmt, ctx)
        elif isinstance(stmt, HirIf):
            return self._lower_hir_if(stmt, hu, ctx, declared)
        elif isinstance(stmt, HirDoLoop):
            return self._lower_hir_do(stmt, hu, ctx, declared)
        elif isinstance(stmt, HirGoto):
            target = getattr(stmt, 'target_label', 0)
            if target:
                return [CppGoto(label=target)]
            return None
        elif isinstance(stmt, HirReturn):
            is_prog = hu.kind == HirUnitKind.PROGRAM if hasattr(hu, 'kind') else False
            is_func = hu.kind == HirUnitKind.FUNCTION if hasattr(hu, 'kind') else False
            if is_func:
                # Fortran function return: return the variable named after the function
                entry_name = getattr(self, '_current_entry_return_name', '')
                func_name = entry_name if entry_name else (hu.name.lower() if hu.name else "")
                ret_var = f"_ret_{func_name}_" if func_name else ""
                return [CppReturn(value=ret_var)]
            if is_prog:
                return [CppReturn(value="0")]
            return [CppReturn(value="")]
        elif isinstance(stmt, HirStop):
            if stmt.message:
                # Try numeric first, then string
                try:
                    code = int(stmt.message)
                    return [CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::stop({code});"))]
                except ValueError:
                    msg_escaped = stmt.message.replace('"', '\\"')
                    return [CppExprStmt(expr_obj=CppRawExpr(text=f'f2c::stop("{msg_escaped}");'))]
            return [CppExprStmt(expr_obj=CppRawExpr(text="f2c::stop();"))]
        elif isinstance(stmt, HirContinue):
            return None
        elif isinstance(stmt, HirDataStmt):
            from src.hir.nodes import HirUnitKind
            stmts = []
            for pair in stmt.pairs:
                target_low = pair.target.lower()
                target_base = target_low.split('(')[0] if '(' in target_low else target_low
                gs = getattr(ctx, 'global_symbols', {})
                tsym = gs.get(target_base)
                is_common = tsym is not None and getattr(tsym, 'is_common', False)

                if is_common and hu.kind != HirUnitKind.PROGRAM:
                    self._collect_common_data(ctx, pair, target_base)
                    continue

                if pair.array_values:
                    val_strs = [self._hir_expr_str(av) for av in pair.array_values if av]
                    val_strs = [s for s in val_strs if s]
                    if val_strs:
                        stmts.append(CppExprStmt(
                            expr_obj=CppRawExpr(
                                text=f"{pair.target} = {{{', '.join(val_strs)}}}")))
                else:
                    val_str = self._hir_expr_str(pair.value)
                    if val_str:
                        if not hasattr(ctx, '_local_data_inits') or ctx._local_data_inits is None:
                            ctx._local_data_inits = {}
                        ctx._local_data_inits[target_base] = val_str
                        stmts.append(CppExprStmt(
                            expr_obj=CppRawExpr(text=f"{pair.target} = {val_str}")))
            return stmts if stmts else None
        elif isinstance(stmt, HirIoStmt):
            return self._lower_hir_io(stmt, ctx)
        elif isinstance(stmt, HirArithmeticIf):
            cond = self._hir_expr_str(stmt.condition)
            if cond:
                lines = [
                    f"if ({cond} < 0) goto label_{stmt.neg_label};",
                    f"if ({cond} == 0) goto label_{stmt.zero_label};",
                    f"goto label_{stmt.pos_label};",
                ]
                return [CppExprStmt(expr_obj=CppRawExpr(text="\n".join(lines)))]
        elif isinstance(stmt, HirSelectCase):
            return self._lower_hir_select_case(stmt, hu, ctx, declared)
        elif isinstance(stmt, HirAllocate):
            stmts = []
            for alloc in stmt.allocations:
                dim_strs = [self._hir_expr_str(s) or "0" for s in alloc.shape]
                stmts.append(CppExprStmt(
                    expr_obj=CppRawExpr(text=f"{alloc.name.lower()}.resize({', '.join(dim_strs)})")))
            return stmts if stmts else None
        elif isinstance(stmt, HirDeallocate):
            return [CppExprStmt(
                expr_obj=CppRawExpr(text=f"{stmt.names[0].lower()}.clear()"))] if stmt.names else None
        return None

    # ── HirStmt → CppIR helpers ──────────────────────────────────────

    def _lower_hir_decl(self, stmt, ctx, declared: Dict[str, CppType]):
        """Lower HirDeclaration to CppVarDecl list.

        After DeclResolutionPass, all HirSymbols have cpp_type + cpp_name resolved.
        Only filtering and Cray pointee view emission remain.
        """
        stmts = []
        param_names = getattr(self, '_current_unit_params', set())
        all_names = getattr(self, '_all_unit_names', set())
        call_names = getattr(self, '_all_call_targets', set())
        hu_name = getattr(self, '_current_unit_name', '')
        gs = getattr(ctx, 'global_symbols', {})

        for sym in stmt.variables:
            vname = sym.name.lower()

            # Skip function return variable (emitted separately)
            if hu_name and vname == hu_name:
                continue
            # Skip function params (void* ABI handles them)
            if vname in param_names:
                continue
            # Skip EXTERNAL functions and call targets
            gs_sym = gs.get(vname)
            if gs_sym and gs_sym.is_external:
                continue
            if vname in call_names or vname in all_names:
                continue
            if vname in ('flush',):
                continue

            # Cray pointee with param pointer → emit view construction
            if gs_sym and gs_sym.is_cray_pointee and gs_sym.cray_pointer_name:
                ptr = gs_sym.cray_pointer_name
                if ptr in param_names:
                    cpp_type = gs_sym.cpp_type or CppFundamentalType("f2c_integer", 4)
                    elem = cpp_type.element_type if isinstance(cpp_type, CppArrayType) else cpp_type
                    elem_name = elem.name if hasattr(elem, 'name') and elem.name else "f2c_integer"
                    ext = cpp_type.extents[0] if isinstance(cpp_type, CppArrayType) and cpp_type.extents else "0"
                    decl_str = (f"f2c::arr<{elem_name}, 1> {gs_sym.cpp_name}("
                                f"reinterpret_cast<{elem_name}*>("
                                f"static_cast<std::intptr_t>({ptr})), "
                                f"std::array<int, 1>{{{ext}}})")
                    declared[vname] = cpp_type
                    stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=decl_str)))
                    continue

            # Use pre-resolved cpp_type and cpp_name from HirSymbol
            # Prefer gs_sym.cpp_type (processed by DeclResolutionPass with array wrapping)
            # over sym.cpp_type (raw HirDeclaration type) when both are available.
            from src.passes.infrastructure import is_void_cpp_type as _is_void
            if gs_sym and not _is_void(gs_sym.cpp_type):
                cpp_type = gs_sym.cpp_type
            else:
                cpp_type = sym.cpp_type
            if cpp_type is None:
                cpp_type = CppFundamentalType("f2c_real", ctx.real_width if hasattr(ctx, 'real_width') else 4)
            safe_name = gs_sym.cpp_name if gs_sym and gs_sym.cpp_name else _safe_ident(vname)
            is_save = bool(gs_sym and gs_sym.is_save)
            is_array = isinstance(cpp_type, CppArrayType)

            init_str = None
            if hasattr(sym, 'init_value_str') and sym.init_value_str:
                init_str = sym.init_value_str
            elif sym.init_value is not None:
                init_str = self._hir_expr_str(sym.init_value)

            if is_array:
                stmts.append(CppVarDecl(name=safe_name, type=cpp_type, init=None, is_static=is_save))
                if init_str is not None:
                    stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=f"{safe_name} = {init_str}")))
            else:
                stmts.append(CppVarDecl(name=safe_name, type=cpp_type, init=init_str, is_static=is_save))
            declared[vname] = cpp_type

        return stmts if stmts else None

    def _lower_hir_slice_assign(self, stmt, ctx):
        """Lower a slice assignment (a(1:3) = expr) to a for loop.

        Fortran array slices like a(1:3) = b(1:3, 2) - b(1:3, 1) are converted
        to element-wise loops: for (i = lo; i <= hi; ++i) a(i) = b(i, 2) - b(i, 1);
        """
        from src.hir.nodes import HirArrayRef, HirSubstringRef
        
        if isinstance(stmt.target, HirSubstringRef):
            tgt_name = stmt.target.name.lower()
            lo_s = self._hir_expr_str(stmt.target.start) or "1"
            hi_s = self._hir_expr_str(stmt.target.end) or lo_s
        elif isinstance(stmt.target, HirArrayRef):
            tgt_name = stmt.target.name.lower()
            first_range = None
            for i in stmt.target.indices:
                if isinstance(i, (list, tuple)) and i:
                    first_range = i
                    break
            if not first_range or len(first_range) < 2:
                return None
            lo_s = self._hir_expr_str(first_range[0]) or "1"
            hi_s = self._hir_expr_str(first_range[1]) or lo_s
        else:
            return None
        
        loop_var = f"_f2c_s{getattr(self, '_cat_counter', 0)}"
        self._cat_counter = getattr(self, '_cat_counter', 0) + 1
        
        # Build expressions with range indices replaced by loop variable
        # Replace all occurrences of range [lo, hi] with the loop variable
        def _replace_ranges(expr, lv):
            if expr is None:
                return None
            from src.hir.nodes import (HirArrayRef, HirSubstringRef, 
                HirBinaryOp, HirUnaryOp, HirVariable, HirFunctionCall,
                HirLiteral, HirArrayConstructor, HirImpliedDo, HirMemberAccess)
            if isinstance(expr, HirBinaryOp):
                left = _replace_ranges(expr.left, lv)
                right = _replace_ranges(expr.right, lv)
                if left and right:
                    op = expr.op
                    op_map = {"+": "+", "-": "-", "*": "*", "/": "/", "**": "pow",
                              ".EQ.": "==", ".NE.": "!=", ".LT.": "<", ".LE.": "<=",
                              ".GT.": ">", ".GE.": ">=", ".AND.": "&&", ".OR.": "||",
                              "//": "+"}
                    cpp_op = op_map.get(op, op)
                    if op == "**":
                        return f"f2c::pow({left}, {right})"
                    return f"({left} {cpp_op} {right})"
                return None
            if isinstance(expr, HirUnaryOp):
                inner = _replace_ranges(expr.operand, lv)
                if inner:
                    op = expr.op
                    if op == "-": return f"(-{inner})"
                    if op == ".NOT.": return f"(!{inner})"
                    return f"({op}{inner})"
                return None
            if isinstance(expr, HirFunctionCall):
                raw_args = [a.expr if hasattr(a, 'expr') else a for a in expr.args]
                args = [_replace_ranges(a, lv) for a in raw_args]
                args_strs = [a for a in args if a]
                name = expr.name.lower()
                if expr.is_intrinsic:
                    from src.ast_nodes import FORTRAN_INTRINSIC_TO_C
                    c_name = FORTRAN_INTRINSIC_TO_C.get(expr.name.upper())
                    if c_name:
                        return f"{c_name}({', '.join(args_strs)})"
                return f"{name}({', '.join(args_strs)})"
            if isinstance(expr, HirLiteral):
                return self._hir_literal_str(expr)
            if isinstance(expr, HirVariable):
                return expr.name.lower()
            if isinstance(expr, HirSubstringRef):
                lo_s = self._hir_expr_str(expr.start) or "1"
                hi_s = self._hir_expr_str(expr.end) or lo_s
                # Single-element character substring → character access
                if lo_s == hi_s:
                    return f"{expr.name.lower()}({lo_s})"
                return None
            if isinstance(expr, HirArrayRef):
                has_range = any(isinstance(i, (list, tuple)) for i in expr.indices)
                if has_range:
                    new_indices = []
                    for i in expr.indices:
                        if isinstance(i, (list, tuple)):
                            new_indices.append(lv)
                        else:
                            new_indices.append(self._hir_expr_str(i) or "?")
                    return f"{expr.name.lower()}({', '.join(new_indices)})"
                return self._hir_expr_str(expr)
            return self._hir_expr_str(expr)
        
        val_str = _replace_ranges(stmt.value, loop_var)
        if val_str is None:
            return None
        
        body = [CppExprStmt(expr_obj=CppRawExpr(
            text=f"{tgt_name}({loop_var}) = {val_str}"))]
        return [CppFor(
            init=f"f2c_integer {loop_var} = {lo_s}",
            cond_obj=CppRawExpr(text=f"{loop_var} <= {hi_s}"),
            incr=f"++{loop_var}",
            body=body)]
    
    def _lower_hir_assign(self, stmt, ctx):
        """Lower HirAssignment to CppExprStmt.

        Statement functions are detected by StatementFunctionPass (runs earlier)
        and marked via stmt.is_stmt_func.  This method only does mechanical
        translation — no semantic analysis.

        Also renames function return value assignments: if the target is the
        function name itself (e.g. `fun = 'x'` in function `fun`), the C++
        return variable uses the mangled name (`fun_`).
        """
        from src.hir.nodes import HirArrayRef, HirSubstringRef, HirVariable
        is_stmt_func = getattr(stmt, 'is_stmt_func', False)
        
        # Check for array slice assignment: target has range indices
        is_slice = False
        if isinstance(stmt.target, (HirArrayRef, HirSubstringRef)):
            if isinstance(stmt.target, HirArrayRef):
                if any(isinstance(i, (list, tuple)) for i in stmt.target.indices):
                    is_slice = True
            elif isinstance(stmt.target, HirSubstringRef):
                if stmt.target.start is not None or stmt.target.end is not None:
                    is_slice = True
        
        if is_slice:
            return self._lower_hir_slice_assign(stmt, ctx)
        # Statement function check: StatementFunctionPass (earlier) sets is_stmt_func flag.

        if is_stmt_func:
            name = stmt.target.name.lower()
            self._stmt_func_names.add(name)
            # Params come from indices
            params = []
            param_types = {}
            for idx in stmt.target.indices:
                if isinstance(idx, HirVariable):
                    pname = idx.name.lower()
                    params.append(pname)
                    first = pname[0] if pname else 'i'
                    ptype = "f2c_integer" if first in 'ijklmn' else "f2c_real"
                    param_types[pname] = ptype
            param_strs = [f"{param_types.get(p, 'f2c_integer')} {p}" for p in params]
            val_str = self._hir_expr_str(stmt.value)
            if val_str:
                return [CppExprStmt(expr_obj=CppRawExpr(
                    text=f"auto {_safe_ident(name)} = []({', '.join(param_strs)}) {{ return {val_str}; }}"))]
            return None

        # Rename function return value assignments: `fun = expr` → `_ret_fun_ = expr`
        # (handled by _hir_expr_str which maps HirVariable to _ret_{name}_)
        tgt = self._hir_expr_str(stmt.target)
        if tgt and isinstance(stmt.target, HirVariable):
            if tgt == getattr(self, '_current_unit_name', ''):
                tgt = f"_ret_{getattr(self, '_current_unit_name', '')}_"
            else:
                # Also check ENTRY point names
                if hasattr(self, '_current_entry_names'):
                    raw_name = stmt.target.name.lower()
                    if raw_name in self._current_entry_names:
                        tgt = f"{raw_name}_"
        val = self._hir_expr_str(stmt.value)
        if tgt and val:
            return [CppExprStmt(expr_obj=CppRawExpr(text=f"{tgt} = {val}"))]
        return None

    def _lower_hir_call(self, stmt, ctx):
        """Lower HirCall to list of CppStatement(s)."""
        name = stmt.name.lower()

        # Helper: get HirExpr from a HirCallArg (or raw HirExpr for backward compat)
        def _expr(a):
            return a.expr if hasattr(a, 'expr') else a

        # Special runtime functions (use raw expr access)
        if name == "free":
            args = [self._hir_expr_str(_expr(a)) or "nullptr" for a in stmt.args]
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::fortran_free({', '.join(args)})"))]
        if name in ("flush", "fortran_flush"):
            all_names = getattr(self, '_all_unit_names', set())
            if name not in all_names:
                unit_str = self._hir_expr_str(_expr(stmt.args[0])) if stmt.args else "6"
                return [CppExprStmt(expr_obj=CppRawExpr(
                    text=f"fflush(f2c::units().get_fp({unit_str}))"))]
        if name == "etime":
            args = [self._hir_expr_str(_expr(a)) or "nullptr" for a in stmt.args]
            arg_strs = []
            for a, arg in zip(stmt.args, args):
                ea = _expr(a)
                a_gs = ctx.global_symbols.get(ea.name.lower()) if hasattr(ea, 'name') else None
                if a_gs and getattr(a_gs, 'is_array', False):
                    arg_strs.append(f"{arg}.data()")
                else:
                    arg_strs.append(f"&{arg}" if arg else "nullptr")
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::etime({', '.join(arg_strs)})"))]
        if name == "date":
            arg = self._hir_expr_str(_expr(stmt.args[0])) if stmt.args else ""
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::date({arg}.data(), {arg}.size())"))]
        if name == "time":
            arg = self._hir_expr_str(_expr(stmt.args[0])) if stmt.args else ""
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::time({arg}.data(), {arg}.size())"))]
        if name == "cpu_time":
            arg = self._hir_expr_str(_expr(stmt.args[0])) if stmt.args else ""
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::cpu_time({arg})"))]
        if name == "getenv":
            name_str = self._hir_expr_str(_expr(stmt.args[0])) if stmt.args else ""
            val_str = self._hir_expr_str(_expr(stmt.args[1])) if len(stmt.args) > 1 else ""
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::getenv({name_str}, {val_str})"))]
        if name == "exit":
            arg = self._hir_expr_str(_expr(stmt.args[0])) if stmt.args else "0"
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"std::exit({arg})"))]
        if name == "random_number":
            arg = self._hir_expr_str(_expr(stmt.args[0])) if stmt.args else ""
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::random_number({arg})"))]
        if name == "date_and_time":
            args = [self._hir_expr_str(_expr(a)) or "" for a in stmt.args]
            arg_strs = []
            for a, arg in zip(stmt.args, args):
                ea = _expr(a)
                a_gs = ctx.global_symbols.get(ea.name.lower()) if hasattr(ea, 'name') else None
                if a_gs and getattr(a_gs, 'is_array', False):
                    arg_strs.append(f"{arg}.data()")
                else:
                    arg_strs.append(arg if arg else "0")
            arg_list = ", ".join(arg_strs) or "0"
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::date_and_time({arg_list})"))]

        # ── General subroutine call — build args via pre-classified ABI ──
        extra_stmts: List[CppStatement] = []
        call_args: List[str] = []
        temp_counter = 0

        abi_map = {
            "scalar": None,           # → &arg
            "array": None,            # → arg.data()
            "char_star": None,        # → arg.data() + hidden len
            "external_func": None,    # → reinterpret_cast<void*>(&func_)
            "literal": None,          # → f2c_arg(arg)
            "subroutine_dummy": None, # → through function pointer (unchanged)
        }

        for a in stmt.args:
            ea = _expr(a)
            arg_str = self._hir_expr_str(ea)
            abi = getattr(a, 'arg_abi', '') or "scalar"

            if abi == "char_star" and not self._is_simple_var(ea):
                temp_counter += 1
                temp_name = f"_f2c_cat_{temp_counter}"
                extra_stmts.append(CppExprStmt(
                    expr_obj=CppRawExpr(text=f"auto {temp_name} = std::string({arg_str})")))
                call_args.append(f"{temp_name}.data()")
                call_args.append(f"{temp_name}.size()")
            elif abi == "char_star":
                call_args.append(f"{arg_str}.data()")
                call_args.append(str(getattr(a, 'char_len', 0)))
            elif abi == "scalar":
                call_args.append(f"&{arg_str}" if arg_str else "nullptr")
            elif abi == "array":
                call_args.append(f"{arg_str}.data()")
            elif abi == "external_func":
                ea_name = ea.name.lower() if hasattr(ea, 'name') else arg_str
                call_args.append(f"reinterpret_cast<void*>(&{ea_name}_)")
            elif abi == "literal":
                call_args.append(f"f2c_arg({arg_str})")
            elif abi == "subroutine_dummy":
                call_args.append(arg_str)
            else:
                call_args.append(f"f2c_arg({arg_str})")

        if not call_args:
            call_expr = f"F2C_ABI_PROC({name})()"
            return [CppExprStmt(expr_obj=CppRawExpr(text=call_expr))]

        # Pad call args to match definition param count + max observed args
        raw_name = name
        h_units = getattr(ctx, 'hir_units', [])
        func_hu = next((hu for hu in h_units if hu.name.lower() == raw_name), None)
        if func_hu:
            for _ in range(max(0, len(func_hu.params) - len(call_args))):
                call_args.append("nullptr")
        call_counts = getattr(ctx, 'call_arg_counts', {}) or {}
        max_args = call_counts.get(raw_name, -1)
        for _ in range(max(0, max_args - len(call_args))):
            call_args.append("nullptr")

        call_expr = f"F2C_ABI_PROC({name})({', '.join(call_args)})"

        # EXTERNAL function pointer dispatch
        current_params = getattr(self, '_current_unit_params', set())
        gs = getattr(ctx, 'global_symbols', {})
        callee_sym = gs.get(name)
        if name not in self._all_unit_names and name in current_params:
            from src.abi.calling import param_void_ptr_name
            ptr_name = param_void_ptr_name(CppParam(name=name, type=CppFundamentalType("void", 0), is_void_ptr=True))
            call_expr = f"(*reinterpret_cast<void(*)({', '.join(['void*'] * max(len(call_args), 1))})>({ptr_name}))({', '.join(call_args)})"
        elif name not in self._all_unit_names and callee_sym and callee_sym.is_external:
            from src.abi.calling import param_void_ptr_name
            ptr_name = param_void_ptr_name(CppParam(name=name, type=CppFundamentalType("void", 0), is_void_ptr=True))
            call_expr = f"(*reinterpret_cast<void(*)({', '.join(['void*'] * max(len(call_args), 1))})>({ptr_name}))({', '.join(call_args)})"

        call_stmt = CppExprStmt(expr_obj=CppRawExpr(text=call_expr))
        if extra_stmts:
            return [CppCompound(stmts=extra_stmts + [call_stmt])]
        return [call_stmt]

    @staticmethod
    def _is_simple_var(expr) -> bool:
        """Check if a HIR expression is a simple variable reference."""
        from src.hir.nodes import HirVariable
        return isinstance(expr, HirVariable)

    def _is_subroutine_entry(self, name: str) -> bool:
        """Check if name is an ENTRY point of a SUBROUTINE (returns void)."""
        from src.hir.nodes import HirUnitKind
        h_units = getattr(self, '_all_hir_units', [])
        for hu in h_units:
            if hu.kind == HirUnitKind.SUBROUTINE:
                for entry in getattr(hu, 'entries', []):
                    if entry.name.lower() == name.lower():
                        return True
        return False

    def _collect_common_data(self, ctx: PassContext, pair, target_base: str):
        """Collect COMMON DATA init for emission in main()."""
        common_data = getattr(ctx, '_common_data_init', None)
        if common_data is None:
            ctx._common_data_init = {}
            common_data = ctx._common_data_init
        # Always overwrite: last DATA for a COMMON var wins
        val_str = self._hir_expr_str(pair.value)
        if val_str:
            common_data[target_base] = val_str

    def _collect_func_calls(self, node, result: set):
        """Recursively collect HirFunctionCall names from HIR nodes."""
        from src.hir.nodes import HirFunctionCall, HirAssignment, HirIf, HirDoLoop
        if isinstance(node, HirFunctionCall):
            # Skip intrinsic functions
            from src.ast_nodes import INTRINSIC_NAMES
            if not node.is_intrinsic and node.name.upper() not in INTRINSIC_NAMES:
                result.add(node.name.lower())
        if isinstance(node, HirAssignment):
            self._collect_func_calls(node.target, result)
            self._collect_func_calls(node.value, result)
        if isinstance(node, HirIf):
            self._collect_func_calls(node.condition, result)
            for s in node.then_body: self._collect_func_calls(s, result)
            for s in node.else_body: self._collect_func_calls(s, result)
        if isinstance(node, HirDoLoop):
            self._collect_func_calls(node.start, result)
            self._collect_func_calls(node.end, result)
            for s in node.body: self._collect_func_calls(s, result)
        if hasattr(node, 'body') and isinstance(node.body, list):
            for s in node.body: self._collect_func_calls(s, result)
        if hasattr(node, 'target'): self._collect_func_calls(node.target, result)
        if hasattr(node, 'value'): self._collect_func_calls(node.value, result)
        if hasattr(node, 'args'):
            for a in node.args: self._collect_func_calls(a.expr if hasattr(a, 'expr') else a, result)
        # Debug: print any HirArrayRef with name added as call
        from src.hir.nodes import HirArrayRef
        if isinstance(node, HirArrayRef) and node.name.lower() not in result:
            pass  # not a call target

    def _build_implicit_decls(self, unit_implicit, hir_body, body, ctx):
        """Build CppVarDecls for implicit variables not yet declared in body.

        Uses ctx.global_symbols for type info (populated by ImplicitResolverPass).
        unit_implicit is only used as the set of variable names belonging to this unit.
        """
        from src.ast_nodes import FORTRAN_INTRINSIC_TO_C, INTRINSIC_NAMES
        all_units = getattr(self, '_all_unit_names', set())
        all_calls = getattr(self, '_all_call_targets', set())
        stmt_funcs = getattr(self, '_stmt_func_names', set())
        gs = getattr(ctx, 'global_symbols', {})
        cray_ptr_names = {sym.cray_pointer_name for sym in gs.values() if sym.is_cray_pointee and sym.cray_pointer_name}

        body_var_names = {d.name.lower() for d in body if isinstance(d, CppVarDecl)}
        decls: List[CppStatement] = []
        for vname in unit_implicit:
            if vname.upper() in FORTRAN_INTRINSIC_TO_C or vname.upper() in INTRINSIC_NAMES:
                continue
            if vname.lower() in all_units or vname.lower() in all_calls:
                continue
            if vname.lower() in stmt_funcs or vname.lower() in body_var_names:
                continue
            gs_sym = gs.get(vname.lower())
            cpp_type = gs_sym.cpp_type if gs_sym else None
            if is_void_cpp_type(cpp_type):
                continue  # type not resolved by prior passes — skip
            use_as_array = False
            if gs_sym and gs_sym.is_array and gs_sym.dimensions:
                local_decl = any(
                    hasattr(s, 'variables') and any(v.name.lower() == vname.lower() for v in s.variables)
                    for s in hir_body)
                use_as_array = local_decl
            if use_as_array:
                extents = [str(d.upper) if d.upper and d.upper > 0 else "0" for d in gs_sym.dimensions]
                arr_type = CppArrayType(element_type=cpp_type or CppFundamentalType("f2c_integer", 4),
                                       extents=extents)
                decls.append(CppVarDecl(name=_safe_ident(vname.lower()), type=arr_type))
            else:
                if vname.lower() in cray_ptr_names:
                    cpp_type = CppFundamentalType("f2c_i8", 8)
                decls.append(CppVarDecl(name=_safe_ident(vname.lower()), type=cpp_type, init="{0}"))
        return decls

    @staticmethod
    def _build_common_bindings(common_blocks, declared_names, param_names):
        """Emit COMMON block member declarations and F2C_COMMON bindings.

        Returns (var_decls, unit_commons, safe_names) where:
          - var_decls: List[CppStatement] — CppVarDecl + CppExprStmt for F2C_COMMON
          - unit_commons: list of CppCommonBlock that this unit references
          - safe_names: set of safe_ident'd member names (for body dedup)
        """
        var_decls: List[CppStatement] = []
        unit_commons = []
        for cb in common_blocks:
            if not (hasattr(cb, 'members') and hasattr(cb, 'cpp_name')):
                continue
            cb_names = {m.name.lower() for m in cb.members if hasattr(m, 'name') and m.name}
            if cb_names & declared_names:
                unit_commons.append(cb)

        safe_names = set()
        for cb in unit_commons:
            if not (hasattr(cb, 'members') and hasattr(cb, 'cpp_name')):
                continue
            cb_bindings = []
            for m in cb.members:
                if not (hasattr(m, 'name') and m.name):
                    continue
                mname = m.name.lower()
                if mname not in declared_names:
                    continue
                if mname in param_names:
                    cb_bindings.append(mname)
                    continue
                safe_mname = _safe_ident(mname)
                if m.is_array and m.array_extents:
                    elem = m.type if (hasattr(m.type, 'name') and m.type.name) else CppFundamentalType("f2c_integer", 4)
                    var_decls.append(CppVarDecl(
                        name=safe_mname, type=CppArrayType(element_type=elem, extents=list(m.array_extents))))
                else:
                    mt_name = m.type.name if (hasattr(m.type, 'name') and m.type.name) else "f2c_integer"
                    var_decls.append(CppVarDecl(
                        name=safe_mname, type=CppNamedType(name=f"f2c::common_ref<{mt_name}>"),
                        init="{}"))
                cb_bindings.append(safe_mname)
                safe_names.add(safe_mname)
            if cb_bindings:
                filtered = [n for n in cb_bindings if n not in param_names]
                if filtered:
                    var_decls.append(CppExprStmt(
                        expr_obj=CppRawExpr(text=f"F2C_COMMON({cb.cpp_name.rstrip('_')}), {', '.join(filtered)}")))
        return var_decls, unit_commons, safe_names

    @staticmethod
    def _build_fwd_decl(func, param_void_ptr_name) -> str:
        """Build a forward declaration string for a CppFunction."""
        from src.cpp_ir.cpp_types import CppFundamentalType
        ret = "void"
        if not (isinstance(func.return_type, CppFundamentalType) and func.return_type.name == "void"):
            from src.cpp_ir.emitter import emit_type
            ret = emit_type(func.return_type)
        used_names = set()
        params = []
        for p in func.params:
            if p.is_void_ptr:
                pname = param_void_ptr_name(p, used_names)
                used_names.add(pname)
                params.append(f"void* {pname}")
            else:
                pname = p.name
                if pname in used_names:
                    i = 1
                    while f"{pname}_{i}" in used_names:
                        i += 1
                    pname = f"{pname}_{i}"
                used_names.add(pname)
                from src.cpp_ir.emitter import emit_type as _et
                params.append(f"{_et(p.type)} {pname}")
        sig = f"{ret} {func.name}({', '.join(params)});"
        return sig

    def _lower_hir_if(self, stmt, hu, ctx, declared):
        """Lower HirIf to CppIf."""
        cond = self._hir_expr_str(stmt.condition)
        if cond is None:
            return None
        then_body = []
        for s in stmt.then_body:
            r = self._lower_hir_stmt(s, hu, ctx, declared)
            if r:
                then_body.extend(r if isinstance(r, list) else [r])
        else_body = []
        for s in stmt.else_body:
            r = self._lower_hir_stmt(s, hu, ctx, declared)
            if r:
                else_body.extend(r if isinstance(r, list) else [r])
        if else_body:
            return [CppIf(cond_obj=CppRawExpr(text=cond), then_body=then_body, else_body=else_body)]
        return [CppIf(cond_obj=CppRawExpr(text=cond), then_body=then_body)]

    def _lower_hir_do(self, stmt, hu, ctx, declared):
        """Lower HirDoLoop to CppFor."""
        # Handle DO WHILE separately
        if stmt.is_do_while and stmt.while_condition:
            cond = self._hir_expr_str(stmt.while_condition) or "true"
            body = []
            for s in stmt.body:
                r = self._lower_hir_stmt(s, hu, ctx, declared)
                if r:
                    body.extend(r if isinstance(r, list) else [r])
            return [CppWhile(cond_obj=CppRawExpr(text=cond), body=body)]

        var = stmt.var_name.lower()
        start = self._hir_expr_str(stmt.start) if stmt.start else "1"
        end = self._hir_expr_str(stmt.end) if stmt.end else "1"
        step = self._hir_expr_str(stmt.step) if stmt.step else None

        body = []
        for s in stmt.body:
            r = self._lower_hir_stmt(s, hu, ctx, declared)
            if r:
                body.extend(r if isinstance(r, list) else [r])

        if start is None or end is None:
            return None

        # Flow analysis: does this DO have GOTOs that exit the loop?
        do_key = (var, stmt.terminal_label)
        do_flow = self._do_flow_by_key.get(do_key)
        has_exit_goto = bool(do_flow and do_flow.exit_gotos)

        if has_exit_goto:
            # Hoist: declare loop variable before loop, use simple init
            init = f"{var} = {start}"
            decl = CppVarDecl(name=var, type=CppFundamentalType("f2c_integer", ctx.int_width), init="{0}")
            cond = f"{var} <= {end}"
            incr = f"{var} += {step}" if step else f"++{var}"
            return [decl, CppFor(init=init, cond_obj=CppRawExpr(text=cond), incr=incr, body=body)]

        init = f"f2c_integer {var} = {start}"
        cond = f"{var} <= {end}"
        incr = f"{var} += {step}" if step else f"++{var}"
        return [CppFor(init=init, cond_obj=CppRawExpr(text=cond), incr=incr, body=body)]

    def _lower_hir_io(self, stmt, ctx):
        """Lower HirIoStmt using io.py module."""
        from src.lowering.io import transform_io as _io_xform
        from src.lowering.context import LoweringContext
        from src.lowering.expr import expr_str as _base_expr_str

        # Build custom expr_str with global_symbols for vector subscript detection
        gs = getattr(self, '_global_symbols', {})

        def _io_expr_str(node, symtab=None, contained=None):
            """expr_str wrapper with global_symbols for vector subscript."""
            s = _base_expr_str(node, lctx.symtab, contained)
            if s and isinstance(node, dict) and node.get("__type__") == "ArrayRef":
                name = node.get("name", "").lower()
                name_sym = gs.get(name)
                if name_sym and getattr(name_sym, 'is_array', False):
                    indices = node.get("indices", [])
                    has_vec = False
                    for idx in indices:
                        if isinstance(idx, dict) and idx.get("__type__") == "Identifier":
                            i_name = idx.get("name", "").lower()
                            i_sym = gs.get(i_name)
                            if i_sym and getattr(i_sym, 'is_array', False):
                                has_vec = True
                                break
                    if has_vec:
                        # Rebuild: vector_subscript(name, idx)
                        from src.lowering.expr import expr_str as _es
                        idx_strs = []
                        for idx_node in indices:
                            if isinstance(idx_node, list):
                                lo = _es(idx_node[0], symtab, contained) or "1"
                                hi = _es(idx_node[1], symtab, contained) or "1"
                                idx_strs.append(f"{lo}, {hi}")
                            else:
                                idx_strs.append(_es(idx_node, symtab, contained) or "?")
                        return f"f2c::vector_subscript({name}, {', '.join(idx_strs)})"
            return s

        # Build the dict format io.py expects
        io_dict = {
            "__type__": "IoStatement",
            "io_type": stmt.io_type,
            "unit": stmt.unit,
            "fmt": stmt.fmt or "*",
            "fmt_label": stmt.fmt_label,
            "rec": getattr(stmt, 'rec', None),
            "io_list": [self._hir_expr_to_dict(e) for e in stmt.io_list],
            "err_label": stmt.err_label,
            "end_label": stmt.end_label,
            "iostat_var": stmt.iostat_var,
            "advance": getattr(stmt, 'advance', ''),
            "file": stmt.file,
            "status": stmt.status,
            "access": stmt.access,
            "form": stmt.form,
            "recl": getattr(stmt, 'recl', None),
            "action": getattr(stmt, 'action', '') or '',
            "position": getattr(stmt, 'position', '') or '',
            "delim": getattr(stmt, 'delim', '') or '',
            "pad": getattr(stmt, 'pad', '') or '',
            "blank": getattr(stmt, 'blank', '') or '',
            "pos": getattr(stmt, 'pos', 0) or 0,
            # err_label already added above
            "internal_file": stmt.internal_file,
        }
        # Clean None values
        io_dict = {k: v for k, v in io_dict.items() if v is not None and v != "" and v != 0}

        lctx = LoweringContext(
            format_labels=getattr(ctx, 'format_labels', {}) or {},
            cat_counter=getattr(self, '_io_cat_counter', 0),
        )
        self._io_cat_counter = lctx.cat_counter + len(stmt.io_list)
        # Populate symtab with CHARACTER variables for internal file detection
        from src.cpp_ir.cpp_types import CppStringType as _Cst
        from src.symbol_table import SymbolTable as _ST
        from src.hir.nodes import HirSymbol as _HS, HirUnit as _HU
        char_vars = {vn for vn, vt in gs.items()
                     if hasattr(vt, 'cpp_type') and not getattr(vt, 'is_array', False) and (
                         isinstance(getattr(vt, 'cpp_type', None), _Cst) or
                         (hasattr(getattr(vt, 'cpp_type', None), 'element_type') and
                          isinstance(getattr(vt, 'cpp_type', None).element_type, _Cst)))}
        # Also add variables whose fortran_type is CHARACTER (includes
        # assumed-char params where cpp_type is None but the fortran type
        # is correctly set to CHARACTER).  Exclude array variables (their
        # element type may be CHARACTER but the variable itself is an array,
        # accessed via array indexing, not as a string).
        char_vars.update(vn for vn, vt in gs.items()
                         if hasattr(vt, 'fortran_type') and
                         getattr(vt, 'fortran_type', '').upper() in ('CHARACTER',) and
                         not getattr(vt, 'is_array', False))
        # Also add CHARACTER*(*) params (assumed-char) which have cpp_type=None
        # but are still CHARACTER variables for internal file detection.
        h_units = getattr(ctx, 'hir_units', []) or []
        for hu in h_units:
            for hp in hu.params:
                if hp.is_assumed_char and hp.name.lower():
                    char_vars.add(hp.name.lower())
        if char_vars:
            lctx.symtab = _ST()
            scope = lctx.symtab._scopes[0]
            for cv in sorted(char_vars):
                scope[cv.lower()] = _HS(name=cv, cpp_name=cv, fortran_type="CHARACTER",
                                         cpp_type=_Cst(length=0))

        return _io_xform(io_dict, lctx, expr_str=_io_expr_str)

    def _lower_hir_select_case(self, stmt, hu, ctx, declared):
        """Lower HirSelectCase to CppSwitch."""
        from src.hir.nodes import HirSelectCase, HirCase

        expr_obj = self._hir_expr_str(stmt.expression)
        if expr_obj is None:
            return None

        cpp_cases = []
        for case in stmt.cases:
            body_stmts = []
            for s in case.body:
                r = self._lower_hir_stmt(s, hu, ctx, declared)
                if r:
                    body_stmts.extend(r if isinstance(r, list) else [r])

            for sel in case.selectors:
                if sel.is_default:
                    cpp_cases.append(CppCase(value="", body=list(body_stmts), is_default=True))
                elif sel.low is not None:
                    val = self._hir_expr_str(sel.low)
                    if sel.high is not None:
                        hi = self._hir_expr_str(sel.high)
                        val = f"{val} ... {hi}"
                    cpp_cases.append(CppCase(value=val or "?", body=list(body_stmts)))

        # Default body (from HirSelectCase.default_body)
        if stmt.default_body:
            def_stmts = []
            for s in stmt.default_body:
                r = self._lower_hir_stmt(s, hu, ctx, declared)
                if r:
                    def_stmts.extend(r if isinstance(r, list) else [r])
            cpp_cases.append(CppCase(value="", body=def_stmts, is_default=True))

        return [CppSwitch(cases=cpp_cases, expr_obj=CppRawExpr(text=expr_obj))]

    def _hir_expr_to_dict(self, expr):
        """Convert HirExpr back to Fortran dict AST format for io.py compatibility."""
        if expr is None:
            return None
        # Handle list (range index: [lo, hi] or [lo, hi, step])
        if isinstance(expr, (list, tuple)):
            return [self._hir_expr_to_dict(e) for e in expr]

        from src.hir.nodes import (HirLiteral, HirVariable, HirArrayRef,
            HirBinaryOp, HirFunctionCall, HirUnaryOp, HirSubstringRef,
            HirMemberAccess, HirImpliedDo, HirArrayConstructor)

        if isinstance(expr, HirLiteral):
            return {"__type__": "Literal", "lit_type": expr.lit_type, "value": expr.value}
        elif isinstance(expr, HirVariable):
            return {"__type__": "Identifier", "name": expr.name}
        elif isinstance(expr, HirArrayRef):
            indices = []
            for i in expr.indices:
                if isinstance(i, (list, tuple)):
                    range_dict = [self._hir_expr_to_dict(x) for x in i if x is not None]
                    indices.append(range_dict)
                else:
                    indices.append(self._hir_expr_to_dict(i))
            return {"__type__": "ArrayRef", "name": expr.name, "indices": indices}
        elif isinstance(expr, HirSubstringRef):
            lo = self._hir_expr_to_dict(expr.start)
            hi = self._hir_expr_to_dict(expr.end)
            result = {"__type__": "SubstringRef", "name": expr.name}
            if lo: result["start"] = lo
            if hi: result["end"] = hi
            return result
        elif isinstance(expr, HirBinaryOp):
            return {"__type__": "BinaryOp", "op": expr.op,
                    "left": self._hir_expr_to_dict(expr.left),
                    "right": self._hir_expr_to_dict(expr.right)}
        elif isinstance(expr, HirUnaryOp):
            return {"__type__": "UnaryOp", "op": expr.op,
                    "operand": self._hir_expr_to_dict(expr.operand)}
        elif isinstance(expr, HirFunctionCall):
            # If this is actually an array access disguised as a function call
            # (parser ambiguity: `a(i,j)` could be array or function),
            # emit it as ArrayRef for io.py compatibility.
            gs = getattr(self, '_global_symbols', {})
            sym = gs.get(expr.name.lower())
            if sym and getattr(sym, 'is_array', False):
                indices = [self._hir_expr_to_dict(a.expr if hasattr(a, 'expr') else a) for a in expr.args]
                return {"__type__": "ArrayRef", "name": expr.name, "indices": indices}
            # Check if this function name is a parameter of the current function
            # (function pointer). If so, emit the call expression directly to
            # bypass io.py's _transform_func_call which would try to use f_().
            current_params = getattr(self, '_current_unit_params', set()) if hasattr(self, '_current_unit_params') else set()
            all_unit_names = getattr(self, '_all_unit_names', set())
            if expr.name.lower() in current_params and expr.name.lower() not in all_unit_names:
                from src.cpp_ir.nodes import CppParam as _CppParam
                from src.abi.calling import param_void_ptr_name as _pvn2
                ptr_name = _pvn2(_CppParam(name=expr.name.lower(), type=CppFundamentalType("void", 0), is_void_ptr=True))
                arg_strs = []
                for a in expr.args:
                    ea = a.expr if hasattr(a, 'expr') else a
                    a_str = self._hir_expr_str(ea) or ""
                    arg_strs.append(a_str)
                # Try void* ABI (one void* per arg)
                void_args = [f"f2c_arg({s})" if s else "nullptr" for s in arg_strs]
                return f"(*reinterpret_cast<f2c_real(*)({', '.join(['void*'] * max(len(void_args), 1))})>({ptr_name}))({', '.join(void_args)})"
            # External character/function call in I/O:
            # Emit raw C++ expression string for the function call.
            all_unit_names = getattr(self, '_all_unit_names', set())
            if expr.name.lower() in all_unit_names:
                func_names = getattr(self, '_all_func_names', set())
                arg_strs = []
                for a in expr.args:
                    ea = a.expr if hasattr(a, 'expr') else a
                    a_str = self._hir_expr_str(ea)
                    gs = getattr(self, '_global_symbols', {})
                    a_gs = gs.get(a_str) if a_str else None
                    if a_gs and getattr(a_gs, 'is_array', False):
                        arg_strs.append(f"{a_str}.data()")
                    else:
                        arg_strs.append(f"f2c_arg({a_str})")
                # FUNCTION calls return a value; SUBROUTINE calls are side-effect-only
                if expr.name.lower() in func_names:
                    # Use directly-mangled name (fun_) for function calls
                    func_call = f"{expr.name.lower()}_({', '.join(arg_strs)})"
                else:
                    func_call = f"F2C_ABI_PROC({expr.name.lower()})({', '.join(arg_strs)})"
                return func_call  # raw string — _transform_io_item returns it as-is
            # Statement function: use the raw C++ expression (no mangling)
            stmt_funcs = getattr(self, '_stmt_func_names', set())
            if expr.name.lower() in stmt_funcs:
                from src.abi.mangle import safe_ident as _safe_id2
                arg_strs2 = [self._hir_expr_str(a.expr if hasattr(a, 'expr') else a) or "" for a in expr.args]
                return f"{_safe_id2(expr.name.lower())}({', '.join(arg_strs2)})"
            return {"__type__": "FunctionCall", "name": expr.name,
                    "args": [self._hir_expr_to_dict(a.expr if hasattr(a, 'expr') else a) for a in expr.args],
                    "is_intrinsic": expr.is_intrinsic}
        elif isinstance(expr, HirMemberAccess):
            target = self._hir_expr_to_dict(expr.target) or {"__type__": "Identifier", "name": "?"}
            return {"__type__": "MemberAccess", "target": target, "member": expr.member}
        elif isinstance(expr, HirImpliedDo):
            # Implied DO inside IO list: collect body elements
            body = [self._hir_expr_to_dict(e) for e in expr.body]
            result = {"__type__": "ImpliedDo", "var": expr.var,
                      "start": self._hir_expr_to_dict(expr.start),
                      "end": self._hir_expr_to_dict(expr.end),
                      "body": body}
            if expr.step is not None:
                result["step"] = self._hir_expr_to_dict(expr.step)
            return result
        elif isinstance(expr, HirArrayConstructor):
            return {"__type__": "ArrayConstructor",
                    "elements": [self._hir_expr_to_dict(e) for e in expr.elements]}
        # Fallback: simple string representation
        return {"__type__": "Identifier", "name": str(expr)}

    # ── Expression helper ────────────────────────────────────────────

    @staticmethod
    def _call_args_exprs(args):
        """Extract HirExpr list from HirCallArg list (backward compat with raw HirExpr)."""
        return [(a.expr if hasattr(a, 'expr') else a) for a in args]

    def _hir_expr_str(self, expr) -> Optional[str]:
        """Convert a HirExpr to a C++ expression string."""
        if expr is None:
            return None
        from src.hir.nodes import (HirLiteral, HirVariable, HirArrayRef,
            HirSubstringRef, HirBinaryOp, HirUnaryOp, HirFunctionCall,
            HirArrayConstructor, HirImpliedDo, HirMemberAccess)

        if isinstance(expr, HirLiteral):
            return self._hir_literal_str(expr)
        elif isinstance(expr, HirVariable):
            # Map function name to mangled return variable (ifun → _ret_fun_)
            cur = getattr(self, '_current_unit_name', '')
            entries = getattr(self, '_current_entry_names', set())
            name = expr.name.lower()
            if name == cur or name in entries:
                return f"_ret_{name}_"
            # Avoid collision with Fortran intrinsic function names
            from src.ast_nodes import FORTRAN_INTRINSIC_TO_C as _FITC, INTRINSIC_NAMES as _IN
            if name.upper() in _FITC or name.upper() in _IN:
                return f"{name}_"
            return _safe_ident(name)
        elif isinstance(expr, HirArrayRef):
            indices = []
            has_range = any(isinstance(i, (list, tuple)) for i in expr.indices)
            if has_range:
                # Multi-dimensional slice: use .slice({lo1, hi1}, {lo2, hi2})
                slice_args = []
                for i in expr.indices:
                    if isinstance(i, (list, tuple)):
                        lo_s = self._hir_expr_str(i[0]) if i and i[0] is not None else "1"
                        hi_s = self._hir_expr_str(i[1]) if len(i) > 1 and i[1] is not None else lo_s
                        slice_args.append(f"{{{lo_s or '1'}, {hi_s or '1'}}}")
                    else:
                        # Scalar index in a slice context: emit as singleton range
                        s = self._hir_expr_str(i) or "1"
                        slice_args.append(f"{{{s}, {s}}}")
                return f"{expr.name.lower()}.slice({', '.join(slice_args)})"
            for i in expr.indices:
                s = self._hir_expr_str(i)
                if s is None:
                    indices.append("0")
                elif s == "?":
                    indices.append("0")
                else:
                    indices.append(s)
            from src.ast_nodes import FORTRAN_INTRINSIC_TO_C as _FITC2, INTRINSIC_NAMES as _IN2
            arr_name = expr.name.lower()
            if arr_name.upper() in _FITC2 or arr_name.upper() in _IN2:
                arr_name = f"{arr_name}_"
            return f"{arr_name}({', '.join(indices)})"
        elif isinstance(expr, HirSubstringRef):
            lo = self._hir_expr_str(expr.start)
            hi = self._hir_expr_str(expr.end)
            gs = getattr(self, '_global_symbols', {})
            sym = gs.get(expr.name.lower())
            is_char = bool(sym and sym.is_assumed_char)  # CharLenPass sets this
            if not is_char and sym and sym.cpp_type:
                from src.cpp_ir.cpp_types import CppStringType as _CST
                is_char = isinstance(sym.cpp_type, _CST) and not sym.is_array
            from src.ast_nodes import FORTRAN_INTRINSIC_TO_C as _FITC_SS, INTRINSIC_NAMES as _IN_SS
            _substr_name = expr.name.lower()
            if _substr_name.upper() in _FITC_SS or _substr_name.upper() in _IN_SS:
                _substr_name = f"{_substr_name}_"
            if is_char:
                if lo and hi:
                    return f"{_substr_name}.substr({lo}, {hi})"
                elif lo:
                    return f"{_substr_name}.substr_from({lo})"
                elif hi:
                    return f"{_substr_name}.substr(1, {hi})"
                # Single character
                return f"{_substr_name}({lo or '1'})"
            # Array slice → slice({lo, hi})
            if lo and hi:
                return f"{_substr_name}.slice({{{lo}, {hi}}})"
            return _substr_name
        elif isinstance(expr, HirBinaryOp):
            left = self._hir_expr_str(expr.left)
            right = self._hir_expr_str(expr.right)
            if left is None or right is None:
                return None
            op = expr.op
            # Map Fortran ops to C++
            op_map = {"+": "+", "-": "-", "*": "*", "/": "/", "**": "pow",
                      ".EQ.": "==", ".NE.": "!=", ".LT.": "<", ".LE.": "<=",
                      ".GT.": ">", ".GE.": ">=", ".AND.": "&&", ".OR.": "||",
                      ".EQV.": "==", ".NEQV.": "!=",
                      "//": "+", "/=": "!="}
            cpp_op = op_map.get(op, op)
            if op == "**":
                return f"f2c::pow({left}, {right})"
            # For assignment '=', return just the RHS (keyword argument value
            # in Fortran intrinsic calls like reshape(..., pad=(/0/)))
            if op == "=" and right:
                return right
            return f"({left} {cpp_op} {right})"
        elif isinstance(expr, HirUnaryOp):
            operand = self._hir_expr_str(expr.operand)
            if operand is None:
                return None
            op = expr.op
            if op == "-": return f"(-{operand})"
            if op == ".NOT.": return f"(!{operand})"
            return f"({op}{operand})"
        elif isinstance(expr, HirFunctionCall):
            name = expr.name.lower()
            gs = getattr(self, '_global_symbols', {})
            sym = gs.get(name)
            raw_args = self._call_args_exprs(expr.args)  # unwrap HirCallArg → HirExpr

            # Intrinsic function → use C++ name
            if expr.is_intrinsic:
                args_raw = [self._hir_expr_str(a) or "" for a in raw_args]
                from src.ast_nodes import FORTRAN_INTRINSIC_TO_C
                c_name = FORTRAN_INTRINSIC_TO_C.get(expr.name.upper())
                if c_name == "strlen":
                    if raw_args:
                        a_name = raw_args[0].name.lower() if hasattr(raw_args[0], 'name') else None
                        if a_name:
                            a_sym = gs.get(a_name)
                            if a_sym and a_sym.is_assumed_char:  # CharLenPass sets this
                                return f"{args_raw[0]}.len()"
                    return f"strlen({', '.join(args_raw)})"
                if c_name:
                    return f"{c_name}({', '.join(args_raw)})"
                return f"{name}({', '.join(args_raw)})"

            # Check if this is actually an array access
            if sym and sym.is_array:
                args_raw = [self._hir_expr_str(a) or "0" for a in raw_args]
                has_vector_arg = False
                for a in raw_args:
                    a_name = a.name.lower() if hasattr(a, 'name') else None
                    if a_name and gs.get(a_name) and gs.get(a_name).is_array:
                        has_vector_arg = True
                        break
                if has_vector_arg:
                    return f"f2c::vector_subscript({name}, {', '.join(args_raw)})"
                return f"{name}({', '.join(args_raw)})"

            # Build args: check callee HirUnit params for is_assumed_char
            callee_hu = next((hu for hu in self._all_hir_units if hu.name.lower() == name), None)
            args_with_len = []
            is_stmt_func = name in getattr(self, '_stmt_func_names', set())
            for i, a in enumerate(raw_args):
                arg_str = self._hir_expr_str(a) or ""
                is_char_callee = bool(callee_hu and i < len(callee_hu.params) and callee_hu.params[i].is_assumed_char)
                if is_stmt_func:
                    args_with_len.append(arg_str)
                elif hasattr(a, 'name'):
                    a_gs = gs.get(a.name.lower())
                    if a_gs and a_gs.is_array:
                        args_with_len.append(f"{arg_str}.data()")
                    elif a_gs and a_gs.is_assumed_char:
                        args_with_len.append(f"{arg_str}.data()")
                    else:
                        args_with_len.append(f"f2c_arg({arg_str})")
                else:
                    args_with_len.append(f"f2c_arg({arg_str})")
                if is_char_callee:
                    if hasattr(a, 'name'):
                        a_sym = gs.get(a.name.lower())
                        if a_sym and isinstance(a_sym.cpp_type, CppStringType) and hasattr(a_sym.cpp_type, 'length'):
                            args_with_len.append(str(a_sym.cpp_type.length))
                        elif a_sym and isinstance(a_sym.cpp_type, CppStringType):
                            args_with_len.append("0")
                        else:
                            args_with_len.append("0")
                    else:
                        args_with_len.append("0")

            if sym is None and name in getattr(self, '_stmt_func_names', set()):
                return f"{_safe_ident(name)}({', '.join(args_with_len)})"
            if self._is_subroutine_entry(name):
                return f"(F2C_ABI_PROC({name})({', '.join(args_with_len)}), 0)"
            current_params = getattr(self, '_current_unit_params', set()) if hasattr(self, '_current_unit_params') else set()
            if name in current_params:
                from src.abi.calling import param_void_ptr_name as _pvn
                ptr_name = _pvn(CppParam(name=name, type=CppFundamentalType("void", 0), is_void_ptr=True))
                return f"(*reinterpret_cast<f2c_real(*)(void*)>({ptr_name}))({', '.join(args_with_len)})"
            return f"F2C_ABI_PROC({name})({', '.join(args_with_len)})"
        elif isinstance(expr, HirArrayConstructor):
            vals = [self._hir_expr_str(v) or "0" for v in expr.elements]
            return "{" + ", ".join(vals) + "}"
        elif isinstance(expr, HirImpliedDo):
            # Expand implied DO: (expr, var=start, end, step)
            body_exprs = [self._hir_expr_str(e) for e in expr.body]
            if not body_exprs and expr.var:
                # Simple: (var, var=start, end) → var is the value
                body_exprs = [expr.var.lower()]
            start = self._hir_expr_str(expr.start)
            end = self._hir_expr_str(expr.end)
            step = self._hir_expr_str(expr.step) if expr.step else None
            if start and end and body_exprs:
                try:
                    s_val = int(start)
                    e_val = int(end)
                    s_val_step = int(step) if step else 1
                    expanded = []
                    for val in range(s_val, e_val + 1, s_val_step):
                        for be in body_exprs:
                            expanded.append(be.replace(expr.var.lower(), str(val)))
                    return ", ".join(expanded)
                except (ValueError, TypeError):
                    pass
                be_str = ", ".join(body_exprs)
                return f"/* implied do: {expr.var}={start},{end} */ {be_str}"
            return "0"
        elif isinstance(expr, HirMemberAccess):
            target = self._hir_expr_str(expr.target)
            if target is None:
                return f"/* member */{expr.member}"
            return f"{target}.{expr.member}"
        elif hasattr(expr, 'value'):
            return str(expr.value)
        return str(expr)

    def _hir_literal_str(self, expr) -> str:
        """Convert HirLiteral to C++ literal string."""

        lit_type = expr.lit_type.upper() if expr.lit_type else "INTEGER"
        value = expr.value
        if lit_type in ("INTEGER",):
            v = str(value)
            # Strip Fortran kind suffix: 42_i4, 100_i8
            v = re.sub(r'_[a-zA-Z_]\w*$', '', v)
            return v
        elif lit_type in ("REAL", "DOUBLE"):
            v = str(value)
            # Strip Fortran kind suffix: 1.0_sp, 2.0_dp
            v = re.sub(r'_[a-zA-Z_]\w*$', '', v)
            if "." not in v and "e" not in v.lower():
                v += ".0"
            if lit_type == "REAL" and "." in v:
                v += "f"
            return v
        elif lit_type == "LOGICAL":
            return "true" if str(value).upper() in (".TRUE.", "TRUE", "T", ".T.") else "false"
        elif lit_type == "CHARACTER":
            s = str(value)
            if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
                quote = s[0]
                s = s[1:-1]
                # Fold Fortran doubled quotes: '' → '  or  "" → "
                s = s.replace(quote * 2, quote)
            # Escape for C++
            s = s.replace("\\", "\\\\").replace('"', '\\"')
            return f'"{s}"'
        elif lit_type == "COMPLEX":
            if isinstance(value, list) and len(value) >= 2:
                def _extract_value(v):
                    if isinstance(v, dict):
                        raw = str(v.get("value", "0.0"))
                        # Strip Fortran kind suffix
                        raw = re.sub(r'_[a-zA-Z_]\w*$', '', raw)
                        return raw
                    raw = str(v)
                    raw = re.sub(r'_[a-zA-Z_]\w*$', '', raw)
                    return raw
                def _extract_type_suffix(v):
                    if isinstance(v, dict):
                        lt = v.get("lit_type", "REAL").upper()
                        if lt == "DOUBLE":
                            return ""
                        if lt in ("INTEGER",):
                            return ".0"
                    return ""
                re_val = _extract_value(value[0]) + _extract_type_suffix(value[0])
                im_val = _extract_value(value[1]) + _extract_type_suffix(value[1])
                return f"f2c_complex({re_val}, {im_val})"
            return str(value)
        elif lit_type == "HOLLERITH":
            # Hollerith constant: Ntext → string literal (Hollerith is fundamentally character data)
            # The integer encoding f2c::hollerith<T>() is only used when storing in INTEGER variables,
            # but by default we emit the text as a string literal.
            h_str = str(value)
            m = re.match(r'(\d+)(.*)', h_str)
            if m:
                raw = m.group(2)
                # Strip the Hollerith marker letter (H/h)
                if raw and raw[0].upper() == 'H':
                    raw = raw[1:]
                count = int(m.group(1))
                # Truncate or pad to exactly count characters
                text = raw[:count].ljust(count)
                # Escape for C++ string literal
                text_escaped = text.replace("\\", "\\\\").replace('"', '\\"')
                return f'"{text_escaped}"'
            return str(value)
        return str(value)
