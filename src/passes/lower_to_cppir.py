"""
HIR → CppIR lowering pass.

Takes the parse_result dict (with ctx fully populated by prior passes)
and produces CppTranslationUnit objects ready for the emitter.

Direct HIR lowering (``_lower_hir_units``) converts typed HIR
nodes directly to CppIR using ``src.lowering.*`` modules.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any, Set
import sys, os

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector, SourceLocation
from src.cpp_ir.nodes import (CppTranslationUnit, CppExternBlock,
    CppFunction, CppParam, CppStatement, CppVarDecl, CppExprStmt,
    CppCompound, CppFor, CppWhile, CppIf, CppGoto, CppReturn, CppGlobalVar,
    CppCommonBlock, CppStructDef, CppLabel, CppSwitch, CppCase)
from src.cpp_ir.cpp_types import (CppFundamentalType, CppType,
    CppArrayType, CppStringType)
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
            import os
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
            for block in extern_blocks:
                for func in block.functions:
                    if func.name == "main":
                        continue
                    sig = self._build_fwd_decl(func, param_void_ptr_name)
                    if sig and sig not in seen_fwd:
                        forward_decls.append(sig)
                        seen_fwd.add(sig)

            # Add forward declarations for EXTERNAL functions
            # Only for EXTERNAL functions NOT defined in this compilation unit
            # (those in _all_unit_names already have proper forward decls from the existing mechanism)
            ext_call_args = {}
            for hu in h_units:
                self._count_func_call_args(hu, ext_call_args)
            gs = getattr(ctx, 'global_symbols', {})
            all_param_names = set()
            for hu in h_units:
                for hp in hu.params:
                    all_param_names.add(hp.name.lower())
            # Also add forward decls for any call_target_name that is not a local unit
            call_targets = getattr(self, '_all_call_targets', set())
            # Exclude intrinsic names from forward decls
            from src.ast_nodes import INTRINSIC_NAMES
            for name, sym in gs.items():
                if getattr(sym, 'is_external', False):
                    already_has_decl = any(name in s for s in seen_fwd)
                    if already_has_decl:
                        continue
                    if name in all_param_names:
                        continue
                    if name.upper() in INTRINSIC_NAMES:
                        continue
                    # Use sym.cpp_type if available, else check implicit types
                    if sym.cpp_type and hasattr(sym.cpp_type, 'name') and sym.cpp_type.name:
                        ret_type_name = sym.cpp_type.name
                    else:
                        # Check ImplicitResolverPass results
                        impl_types = getattr(ctx, 'implicit_types', {}) or {}
                        found_type = None
                        for (fid, uname), types in impl_types.items():
                            if name in types:
                                ct = types[name]
                                if hasattr(ct, 'name') and ct.name:
                                    found_type = ct.name
                                    break
                        if found_type:
                            ret_type_name = found_type
                        else:
                            ret_type_name = "f2c_real" if name and name[0] not in 'ijklmn' else "f2c_integer"
                    n_args = ext_call_args.get(name, 1)
                    void_params = ", ".join(["void*"] * n_args)
                    sig = f"{ret_type_name} F2C_ABI_PROC({name})({void_params});"
                    if sig not in seen_fwd:
                        forward_decls.append(sig)
                        seen_fwd.add(sig)
            # Also add forward decls for call_target_names not in gs or not external
            call_targets = getattr(self, '_all_call_targets', set())
            # Exclude intrinsic names from forward decls
            _intrinsic_names_full = set(n.lower() for n in INTRINSIC_NAMES)
            call_targets = call_targets - _intrinsic_names_full
            all_unit_names_lower = {u.lower() for u in getattr(self, '_all_unit_names', set())}
            hs_sources = {hu.name.lower(): hu.source_file for hu in h_units if hu.name}
            # Also map ENTRY point names to their source files
            for hu in h_units:
                for entry in getattr(hu, 'entries', []):
                    hs_sources[entry.name.lower()] = hu.source_file
            curr_source_normalized = os.path.normpath(source_path)
            # Build assumed-char info: which call targets have CHARACTER*(*) args
            assumed_char = getattr(ctx, 'assumed_char_params', {}) or {}
            for cname in call_targets:
                # Skip if this function is defined in the CURRENT source file
                # (its definition is already in extern_c_blocks → fwd decl in seen_fwd)
                def_source = hs_sources.get(cname)
                if def_source and os.path.normpath(def_source) == curr_source_normalized:
                    continue  # defined locally, already has proper decl
                # Skip if this function is defined in a DIFFERENT source file
                # (the cross-file include pass already added #include "other.h"
                # which has the correct forward declaration from the definition).
                if def_source and os.path.normpath(def_source) != curr_source_normalized:
                    continue
                if any(cname in s for s in seen_fwd):
                    continue
                # Determine return type from implicit typing rules
                # First check global_symbols for cpp_type (most reliable)
                gs_sym_cpp = gs.get(cname)
                if gs_sym_cpp and getattr(gs_sym_cpp, 'cpp_type', None) and hasattr(gs_sym_cpp.cpp_type, 'name') and gs_sym_cpp.cpp_type.name not in (None, 'void', ''):
                    ret_type_name = gs_sym_cpp.cpp_type.name
                else:
                    # Check if this call target is a subroutine ENTRY (should return void)
                    is_sub_entry = False
                    for hu in h_units:
                        if hu.kind == HirUnitKind.SUBROUTINE:
                            for entry in getattr(hu, 'entries', []):
                                if entry.name.lower() == cname:
                                    is_sub_entry = True
                                    break
                        if is_sub_entry:
                            break
                    if is_sub_entry:
                        ret_type_name = "void"
                    else:
                        # Try implicit_types as fallback
                        impl_types = getattr(ctx, 'implicit_types', {}) or {}
                        found_type = None
                        for (fid, uname), types in impl_types.items():
                            if cname in types:
                                ct = types[cname]
                                if hasattr(ct, 'name') and ct.name:
                                    found_type = ct.name
                                    break
                        if found_type:
                            ret_type_name = found_type
                        else:
                            ret_type_name = "f2c_real" if cname and cname[0] not in 'ijklmn' else "f2c_integer"
                n_args = ext_call_args.get(cname, 1)
                void_params = ", ".join(["void*"] * n_args)
                sig = f"{ret_type_name} F2C_ABI_PROC({cname})({void_params});"
                forward_decls.append(sig)
                seen_fwd.add(sig)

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
        # Reset emitted labels per unit to avoid cross-unit interference
        self._emitted_labels = set()

        is_func = hu.kind == HirUnitKind.FUNCTION
        is_prog = hu.kind == HirUnitKind.PROGRAM
        name = hu.name.lower() if hu.name else "unnamed"
        declared: Dict[str, CppType] = {}

        # Make global symbols available to _hir_expr_str for type-aware lowering
        self._global_symbols = getattr(ctx, 'global_symbols', {})
        self._global_assumed_char = getattr(ctx, 'assumed_char_params', {}) or {}
        self._stmt_func_names: set = set()  # track statement function names for var decl removal
        self._current_unit_name = hu.name.lower() if hu.name else ""
        self._current_unit_params = {hp.name.lower() for hp in hu.params}
        self._current_entry_names = {e.name.lower() for e in hu.entries}
        self._current_hu = hu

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

        # ── Pre-populate implicit variables ──
        implicit_types = getattr(ctx, 'implicit_types', {}) or {}
        unit_implicit = implicit_types.get((file_id, hu.name), {})
        gs = getattr(ctx, 'global_symbols', {})
        for vname, cpp_type in unit_implicit.items():
            if vname.lower() not in declared:
                # Check if global_symbols has a more specific type (e.g. Cray pointer vars)
                gs_sym = gs.get(vname.lower())
                if gs_sym and gs_sym.cpp_type and getattr(gs_sym.cpp_type, 'name', '') != 'void':
                    declared[vname.lower()] = gs_sym.cpp_type
                else:
                    declared[vname.lower()] = cpp_type

        # ── Lower body ──
        # For units with ENTRY points, the main function body includes ALL code
        # (not trimmed) so labels jumped to from the main entry are defined.
        main_body = hu.body

        # Collect local array names for this unit (used by _abi_arg to decide
        # between .data() and &var for call arguments)
        ctx._local_array_names = set()
        for s in main_body:
            if hasattr(s, 'variables'):
                for v in s.variables:
                    if getattr(v, 'is_array', False) and getattr(v, 'dimensions', []):
                        ctx._local_array_names.add(v.name.lower())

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
        # But first, capture array types from body declarations for param type resolution
        param_body_types = {}
        for s in body:
            if isinstance(s, CppVarDecl) and s.name.lower() in param_names:
                param_body_types[s.name.lower()] = s.type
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
            ret_type = hu.return_type if hu.return_type else CppFundamentalType("void", 0)
            if is_func and (hu.return_type is None or (hasattr(hu.return_type, 'name') and hu.return_type.name == 'void')):
                gs = getattr(ctx, 'global_symbols', {})
                gs_sym = gs.get(name)
                if gs_sym and gs_sym.cpp_type:
                    ret_type = gs_sym.cpp_type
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
        implicit_decls: List[CppStatement] = []
        for vname, cpp_type in unit_implicit.items():
            # Skip names that are known Fortran intrinsic functions — they are
            # handled by the expression/call lowering, not as local variables.
            from src.ast_nodes import FORTRAN_INTRINSIC_TO_C, INTRINSIC_NAMES
            if vname.upper() in FORTRAN_INTRINSIC_TO_C or vname.upper() in INTRINSIC_NAMES:
                continue
            # Skip names that are known function/subroutine/entry names
            # (not local variables — they are function references).
            if vname.lower() in getattr(self, '_all_unit_names', set()):
                continue
            if vname.lower() in getattr(self, '_all_call_targets', set()):
                continue
            if vname.lower() not in {d.name.lower() for d in body if isinstance(d, CppVarDecl)}:
                if vname.lower() in stmt_func_names:
                    continue
                cu_name = getattr(self, '_current_unit_name', '').lower()
                if not any(isinstance(s, CppVarDecl) and s.name.lower() == vname.lower() for s in body):
                    from src.cpp_ir.cpp_types import CppArrayType as CArrType
                    # Check global_symbols for array info (e.g. Cray pointer pointees)
                    # Only use gs_sym if the name also appears in this unit's declarations
                    # to avoid cross-unit contamination from same-named vars in other units
                    gs = getattr(ctx, 'global_symbols', {})
                    gs_sym = gs.get(vname.lower())
                    use_as_array = False
                    if gs_sym and getattr(gs_sym, 'is_array', False) and gs_sym.dimensions:
                        local_decl = any(
                            hasattr(s, 'variables') and any(v.name.lower() == vname.lower() for v in s.variables)
                            for s in hu.body)
                        use_as_array = local_decl
                    if use_as_array:
                        extents = [str(d.upper) if d.upper and d.upper > 0 else "0" for d in gs_sym.dimensions]
                        arr_type = CArrType(element_type=cpp_type or CppFundamentalType("f2c_integer", 4),
                                           extents=extents)
                        implicit_decls.append(CppVarDecl(
                            name=_safe_ident(vname.lower()),
                            type=arr_type,
                        ))
                    else:
                        # Check if this implicit variable is a Cray pointer — if so,
                        # it must be an integer type (holds an address), not REAL.
                        cray_ptrmap = getattr(ctx, '_cray_pointer_map', {})
                        if vname.lower() in cray_ptrmap.values():
                            cpp_type = CppFundamentalType("f2c_i8", 8)
                        implicit_decls.append(CppVarDecl(
                            name=_safe_ident(vname.lower()),
                            type=cpp_type,
                            init="{0}",
                        ))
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
                if not already_in_body and gs_sym.cpp_type and hasattr(gs_sym.cpp_type, 'name') and gs_sym.cpp_type.name not in (None, 'void'):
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
        common_body: List[CppStatement] = []
        cb_bindings: List[str] = []
        unit_declared_names = {vname.lower() for vname in declared}
        # Also include variables from HIR body declarations
        for s in hu.body:
            if hasattr(s, 'variables'):
                for v in s.variables:
                    unit_declared_names.add(v.name.lower())
        # A unit references a COMMON block if any of its members appear in
        # the unit's declaration scope.
        unit_commons = []
        for cb in common_blocks:
            if not (hasattr(cb, 'members') and hasattr(cb, 'cpp_name')):
                continue
            cb_names = {m.name.lower() for m in cb.members if hasattr(m, 'name') and m.name}
            if cb_names & unit_declared_names:
                unit_commons.append(cb)
        
        for cb in unit_commons:
            if not (hasattr(cb, 'members') and hasattr(cb, 'cpp_name')):
                continue
            for m in cb.members:
                if not (hasattr(m, 'name') and m.name):
                    continue
                mname = m.name.lower()
                # Only emit COMMON members that this unit actually declares
                if mname not in unit_declared_names:
                    continue
                # Skip COMMON members that conflict with function params
                if mname in param_names:
                    cb_bindings.append(mname)
                    continue
                if m.is_array and m.array_extents:
                    # COMMON array: use f2c::arr<T,N> (has _bind for F2C_COMMON)
                    from src.cpp_ir.cpp_types import CppArrayType as ArrType
                    elem = m.type if (hasattr(m.type, 'name') and m.type.name) else CppFundamentalType("f2c_integer", 4)
                    common_body.append(CppVarDecl(
                        name=_safe_ident(mname), type=ArrType(element_type=elem, extents=list(m.array_extents))))
                else:
                    # COMMON scalar: use common_ref<T> with _bind support
                    mt = m.type
                    mt_name = mt.name if (hasattr(mt, 'name') and mt.name) else "f2c_integer"
                    from src.cpp_ir.cpp_types import CppNamedType
                    common_body.append(CppVarDecl(
                        name=_safe_ident(mname), type=CppNamedType(name=f"f2c::common_ref<{mt_name}>"),
                        init="{}"))
                cb_bindings.append(_safe_ident(mname))
            if cb_bindings:
                # Filter out param names from F2C_COMMON binding
                filtered_bindings = [n for n in cb_bindings if n not in param_names]
                if filtered_bindings:
                    common_body.append(CppExprStmt(
                        expr_obj=CppRawExpr(text=f"F2C_COMMON({cb.cpp_name.rstrip('_')}), {', '.join(filtered_bindings)}")))

        # Remove body-declared CppVarDecls that overlap with COMMON member names
        # (COMMON section already declares them)
        comm_names = set()
        for cb in unit_commons:
            for m in cb.members:
                if hasattr(m, 'name') and m.name:
                    comm_names.add(m.name.lower())
        # Also filter COMMON names through safe_ident for matching with CppVarDecl names
        safe_comm_names = set()
        for cn in comm_names:
            safe_comm_names.add(_safe_ident(cn))
        # Also skip COMMON members that overlap with function params (those come from void* ABI)
        param_names = {hp.name.lower() for hp in hu.params}
        body = [s for s in body
                if not (isinstance(s, CppVarDecl) and s.name.lower() in (safe_comm_names - param_names))]
        body = common_body + body

        # ── Cray pointer fixup: for Cray pointees with explicit dimensions
        # (declared as owning arrays), check if the Cray pointer is assigned
        # via f2c::loc() — if so, rebuild the pointee as a view over the
        # LOC target so that writes through the pointee alias the target.
        # For Cray pointers assigned via malloc, the fixup redirects the
        # Cray pointer to the pointee's data address.
        cray_ptrmap = getattr(ctx, '_cray_pointer_map', {})
        if cray_ptrmap:
            import re as _re
            loc_targets = {}  # ptr_name → loc_target_name
            for s in body:
                if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'text'):
                    m = _re.match(r'(\w+)\s*=\s*f2c::loc\s*\((\w+)\)', s.expr_obj.text)
                    if m:
                        ptr_name = m.group(1).lower()
                        target_name = m.group(2).lower()
                        loc_targets[ptr_name] = target_name
            for pointee_name, ptr_name in cray_ptrmap.items():
                safe_ptr = _safe_ident(ptr_name)
                safe_pointee = _safe_ident(pointee_name)
                if ptr_name.lower() in loc_targets:
                    # Cray pointer is set via LOC(target) — rebuild pointee as a view
                    # over the target's data and rewrite the LOC to use .data().
                    loc_target = loc_targets[ptr_name.lower()]
                    safe_target = _safe_ident(loc_target)
                    from src.cpp_ir.cpp_types import CppFundamentalType as _CFT
                    from src.cpp_ir.cpp_types import CppArrayType as _CArrT
                    pointee_decl = next((s for s in body
                        if isinstance(s, CppVarDecl) and s.name.lower() == safe_pointee.lower()), None)
                    if pointee_decl:
                        elem_t = (pointee_decl.type.element_type
                                  if isinstance(pointee_decl.type, _CArrT)
                                  else _CFT("f2c_integer", 4))
                        from src.cpp_ir.emitter import emit_type as _emit_t
                        elem_name = _emit_t(elem_t)
                        extent = (pointee_decl.type.extents[0]
                                  if isinstance(pointee_decl.type, _CArrT) and pointee_decl.type.extents
                                  else "1")
                        # Remove owning declaration
                        body = [s for s in body if s is not pointee_decl]
                        # Rewrite LOC: ptest = f2c::loc(buf) → ptest = reinterpret_cast<f2c_i8>(buf.data())
                        for s in body:
                            if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'text'):
                                txt = s.expr_obj.text
                                m2 = _re.match(r'(\w+)\s*=\s*f2c::loc\((\w+)\)', txt)
                                if m2 and m2.group(1).lower() == ptr_name.lower():
                                    s.expr_obj.text = (f"{safe_ptr} = reinterpret_cast<f2c_i8>"
                                                       f"({safe_target}.data())")
                        # Insert view declaration
                        view_decl = CppExprStmt(expr_obj=CppRawExpr(
                            text=f"f2c::arr<{elem_name}, 1> {safe_pointee}"
                                 f"(reinterpret_cast<{elem_name}*>("
                                 f"static_cast<std::intptr_t>({safe_ptr})), "
                                 f"std::array<int, 1>{{{extent}}})"))
                        loc_pos = -1
                        for i, s2 in enumerate(body):
                            if isinstance(s2, CppExprStmt) and hasattr(s2.expr_obj, 'text'):
                                txt = s2.expr_obj.text
                                if txt.startswith(f"{safe_ptr} = reinterpret_cast<f2c_i8>"
                                                  f"({safe_target}.data())"):
                                    loc_pos = i + 1
                                    break
                        body.insert(loc_pos if loc_pos > 0 else 0, view_decl)
                        continue
                # Standard fixup: owning array with malloc-like Cray pointer
                pointee_decl = next((s for s in body
                    if isinstance(s, CppVarDecl) and s.name.lower() == safe_pointee.lower()), None)
                if pointee_decl and not pointee_decl.init:
                    fixup_stmt = CppExprStmt(expr_obj=CppRawExpr(
                        text=f"{safe_ptr} = reinterpret_cast<f2c_i8>({safe_pointee}.data())"))
                    insert_pos = None
                    for i in range(len(body) - 1, -1, -1):
                        s = body[i]
                        if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'text'):
                            text = s.expr_obj.text
                            if text.startswith(f"{safe_ptr} = f2c::fortran_malloc") or \
                               text.startswith(f"{safe_ptr} = f2c::fortran_alloc"):
                                insert_pos = i + 1
                                break
                    if insert_pos is not None:
                        body.insert(insert_pos, fixup_stmt)

        if not is_prog:
            local_data_inits = getattr(ctx, '_local_data_inits', {}) or {}
            if local_data_inits:
                new_body = []
                for s in body:
                    if isinstance(s, CppVarDecl) and s.name.lower() in local_data_inits:
                        # Check if this is a COMMON member (common_ref or CppArrayType)
                        from src.cpp_ir.cpp_types import CppNamedType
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
                        import re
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

        # ── Resolve parameter types from declared variables + global symbols ──
        for hp in hu.params:
            pname = hp.name.lower()
            # First check declared (from body declarations)
            dt = declared.get(pname)
            if dt is not None and hasattr(dt, 'name') and dt.name != 'void':
                hp.cpp_type = dt
            else:
                # Check saved body CppVarDecl types for param-specific array type
                from src.cpp_ir.cpp_types import CppArrayType as CArrType
                body_type = param_body_types.get(pname)
                if body_type is not None and isinstance(body_type, CArrType):
                    hp.cpp_type = body_type
                else:
                    # Fall back to global_symbols — but only if this param actually
                    # has a DIMENSION declaration in this unit (to avoid cross-unit
                    # contamination from same-named arrays in other units)
                    gs = getattr(ctx, 'global_symbols', {})
                    gs_sym = gs.get(pname)
                    if gs_sym and getattr(gs_sym, 'is_array', False) and gs_sym.dimensions:
                        # Verify this param is actually an array in THIS unit's scope
                        local_dim = any(
                            hasattr(s, 'variables') and any(
                                v.name.lower() == pname and getattr(v, 'is_array', False) and getattr(v, 'dimensions', [])
                                for v in s.variables
                            ) for s in hu.body if hasattr(s, 'variables')
                        )
                        if local_dim:
                            from src.cpp_ir.cpp_types import CppArrayType as _InnerCppArrType
                            elem_type = gs_sym.cpp_type
                            if isinstance(elem_type, _InnerCppArrType):
                                elem_type = elem_type.element_type
                            if elem_type is None:
                                # Apply implicit typing: I-N → INTEGER, others → REAL
                                first_char = pname[0] if pname else 'i'
                                if first_char in 'ijklmn':
                                    elem_type = CppFundamentalType("f2c_integer", ctx.int_width)
                                else:
                                    elem_type = CppFundamentalType("f2c_real", ctx.real_width)
                            extents = []
                            for d in gs_sym.dimensions:
                                if d.upper is not None:
                                    lo = d.lower if d.lower is not None else 1
                                    extents.append(str(d.upper - lo + 1))
                                else:
                                    extents.append("0")
                            hp.cpp_type = _CppArrType(element_type=elem_type, extents=extents)
                    if hp.cpp_type is None:
                        if gs_sym and gs_sym.cpp_type:
                            hp.cpp_type = gs_sym.cpp_type
                        elif gs_sym and getattr(gs_sym, 'is_external', False):
                            hp.cpp_type = CppFundamentalType("void", 0)
                        elif pname in call_target_names:
                            hp.cpp_type = CppFundamentalType("void", 0)
                        else:
                            first = pname[0] if pname else 'i'
                            type_name = "f2c_integer" if first in 'ijklmn' else "f2c_real"
                            hp.cpp_type = CppFundamentalType(type_name, ctx.int_width if first in 'ijklmn' else ctx.real_width)

        # ── Parameters ──
        assumed_char = getattr(ctx, 'assumed_char_params', {}) or {}
        func_assumed = assumed_char.get(name, [])
        params = []
        for i, hp in enumerate(hu.params):
            cpp_type = hp.cpp_type or CppFundamentalType("void", 0)
            is_ac = hp.is_assumed_char or i in func_assumed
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

        ret_type = hu.return_type if is_func and hu.return_type else CppFundamentalType("void", 0)
        if is_func and (hu.return_type is None or (hasattr(hu.return_type, 'name') and hu.return_type.name == 'void')):
            # Fall back to global_symbols for function return type
            gs = getattr(ctx, 'global_symbols', {})
            gs_sym = gs.get(name)
            if gs_sym and gs_sym.cpp_type:
                ret_type = gs_sym.cpp_type

        func_name = "main" if is_prog else (
            f"{name}_" if is_func else f"F2C_ABI_PROC({name})")
        if is_prog:
            ret_type = CppFundamentalType("int", 4)
            # Prepend COMMON DATA initialization from subprograms
            common_data_prelude = self._build_common_data_prelude(ctx)
            if common_data_prelude:
                # Find which COMMON blocks to reference for DATA init
                common_data_names = set()
                for s in common_data_prelude:
                    if hasattr(s, 'expr_obj') and hasattr(s.expr_obj, 'text'):
                        import re
                        m = re.match(r'^(\w+)\s*=', s.expr_obj.text)
                        if m:
                            common_data_names.add(m.group(1).lower())
                # Add COMMON declarations for data-initialized variables
                if common_data_names and hasattr(ctx, 'common_blocks_ir'):
                    data_common_body = []
                    existing_names = {
                        s.name.lower() for s in body if isinstance(s, CppVarDecl)
                    }
                    for cb in (ctx.common_blocks_ir or []):
                        cb_names = {m.name.lower() for m in cb.members if hasattr(m, 'name') and m.name}
                        if cb_names & common_data_names:
                            for m in cb.members:
                                mn = _safe_ident(m.name.lower())
                                if mn in common_data_names and mn not in existing_names:
                                    if m.is_array and m.array_extents:
                                        from src.cpp_ir.cpp_types import CppArrayType as ArrType
                                        elem = m.type or CppFundamentalType("f2c_integer", 4)
                                        data_common_body.append(CppVarDecl(
                                            name=mn, type=ArrType(element_type=elem, extents=list(m.array_extents))))
                                    else:
                                        mt_name = m.type.name if (hasattr(m.type, 'name') and m.type.name) else "f2c_integer"
                                        from src.cpp_ir.cpp_types import CppNamedType
                                        data_common_body.append(CppVarDecl(
                                            name=mn, type=CppNamedType(name=f"f2c::common_ref<{mt_name}>"),
                                            init="{}"))
                            bind_names = [cbn for cbn in cb_names if cbn in common_data_names]
                            if bind_names:
                                existing_binding = any(
                                    isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'text')
                                    and f"F2C_COMMON({cb.cpp_name.rstrip('_')})" in s.expr_obj.text
                                    for s in body
                                )
                                if not existing_binding:
                                    data_common_body.append(CppExprStmt(
                                        expr_obj=CppRawExpr(text=f"F2C_COMMON({cb.cpp_name.rstrip('_')}), {', '.join(bind_names)}")))
                    if data_common_body:
                        body = data_common_body + body
                # Inject DATA init after COMMON bindings
                split_idx = 0
                for i, s in enumerate(body):
                    if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'text'):
                        if "F2C_COMMON(" in s.expr_obj.text:
                            split_idx = i + 1
                if split_idx > 0:
                    body = body[:split_idx] + common_data_prelude + body[split_idx:]
                else:
                    body = common_data_prelude + body
                    # Inject DATA init assignments after COMMON bindings
                    split_idx = 0
                    for i, s in enumerate(body):
                        if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'text'):
                            if "F2C_COMMON(" in s.expr_obj.text:
                                split_idx = i + 1
                    if split_idx > 0:
                        body = body[:split_idx] + common_data_prelude + body[split_idx:]
                    else:
                        body = common_data_prelude + body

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
            if parent_gs and parent_gs.cpp_type and hasattr(parent_gs.cpp_type, 'name') and parent_gs.cpp_type.name not in (None, '', 'void'):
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
        # Use a fresh emitted_labels set so entry labels are independent
        saved_labels = set(getattr(self, '_emitted_labels', set()))
        self._emitted_labels = set()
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
        for vname, cpp_type in unit_implicit.items():
            if vname.lower() not in existing_var_names and vname.lower() not in entry_param_names_lower:
                # Check global_symbols for array info (DIMENSION-only decls are not HirDeclaration)
                gs = getattr(ctx, 'global_symbols', {})
                gs_sym = gs.get(vname.lower())
                if gs_sym and getattr(gs_sym, 'is_array', False) and gs_sym.dimensions:
                    from src.cpp_ir.cpp_types import CppArrayType as CArrType
                    extents = [str(d.upper) if d.upper and d.upper > 0 else "0" for d in gs_sym.dimensions]
                    arr_type = CArrType(element_type=cpp_type or CppFundamentalType("f2c_real", ctx.real_width),
                                       extents=extents)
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
                    from src.cpp_ir.cpp_types import CppNamedType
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

        # Handle labels (only at top level, not recursive)
        if stmt.label:
            # Track emitted labels per unit to avoid duplicates (DO loop + CONTINUE)
            if not hasattr(self, '_emitted_labels'):
                self._emitted_labels = set()
            if stmt.label not in self._emitted_labels:
                self._emitted_labels.add(stmt.label)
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
        """Lower HirDeclaration to CppVarDecl list."""
        stmts = []
        param_globals = getattr(ctx, 'param_globals', None) or []
        param_map = {v[0]: (v[1], v[2]) for v in param_globals}
        for sym in stmt.variables:
            vname = sym.name.lower()

            # PARAMETER → local variable (emit BEFORE declared check, since

            # PARAMETER → local variable (emit BEFORE declared check, since
            # implicit typing pre-populates declared before lowering reaches here)
            if vname in param_map:
                ptype, pinit = param_map[vname]
                declared[vname] = ptype
                stmts.append(CppVarDecl(
                    name=_safe_ident(vname), type=ptype,
                    init=pinit, is_constexpr=False, is_const=False))
                continue

            # Skip if already declared with a non-void type (function param, duplicate decl).
            # Void means pre-populated placeholder — overwrite with real type.
            if vname in declared:
                curr = declared[vname]
                if hasattr(curr, 'name') and curr.name == 'void':
                    pass  # placeholder — overwrite
                else:
                    # Still emit if safe_ident would change the name (e.g. C++ keyword)
                    # or if the name collides with a Fortran intrinsic (e.g. index).
                    from src.ast_nodes import FORTRAN_INTRINSIC_TO_C as _FITC4, INTRINSIC_NAMES as _IN4
                    if vname.upper() in _FITC4 or vname.upper() in _IN4:
                        # Don't skip - emit declaration with safe name.
                        # Fall through to normal type resolution below.
                        pass
                    elif _safe_ident(vname) != vname:
                        # Force emit with safe name: create the declaration directly
                        safe_name = _safe_ident(vname)
                        cpp_type = sym.cpp_type
                        if cpp_type is None:
                            cpp_type = curr
                        stmts.append(CppVarDecl(name=safe_name, type=cpp_type, init="{0}"))
                        continue  # Skip the rest of the emit logic
                    else:
                        continue
            # (e.g. CHARACTER FUN*1 inside function FUN — handled via ret_var_name)
            hu_name = getattr(self, '_current_unit_name', '')
            if hu_name and vname == hu_name:
                continue  # return variable emitted separately

            # Skip function/subroutine params — they get void* ABI in emitter's deref block
            param_names = set()
            if hasattr(self, '_current_unit_params'):
                param_names = getattr(self, '_current_unit_params', set())
            if vname in param_names:
                continue

            # Skip EXTERNAL functions — they are not local variables
            gs = getattr(ctx, 'global_symbols', {})
            gs_sym = gs.get(vname)
            if gs_sym and getattr(gs_sym, 'is_external', False):
                continue
            # Skip intrinsic subroutines
            if vname in ('flush',):
                continue
            # Skip function call targets — they are not local variables
            call_names = getattr(self, '_all_call_targets', set())
            if vname in call_names:
                continue
            # Skip if this variable shadows a known function/subroutine/entry name
            all_names = getattr(self, '_all_unit_names', set())
            if vname in all_names:
                continue
            # Skip if this variable shadows a known function/subroutine/entry name
            all_names = getattr(self, '_all_unit_names', set())
            if vname in all_names:
                continue

            # Resolve cpp_type: prefer sym.cpp_type, then derive from var_type/kind/length
            cpp_type = sym.cpp_type
            if cpp_type is None:
                vt = stmt.var_type.upper() if stmt.var_type else "INTEGER"
                # DIMENSION-only statements use implicit typing
                if vt == "DIMENSION":
                    vt = "INTEGER" if vname and vname[0] in 'ijklmn' else "REAL"
                kind = stmt.kind or 0
                length = stmt.length or 0
                if vt == "CHARACTER" and length > 0:
                    cpp_type = CppStringType(length=length)
                elif vt == "CHARACTER":
                    cpp_type = CppStringType(length=1)  # default character*1
                elif vt in ("DOUBLE PRECISION", "DOUBLE"):
                    cpp_type = CppFundamentalType("f2c_double", 8)
                elif vt == "DOUBLE COMPLEX":
                    cpp_type = CppFundamentalType("f2c_dcomplex", 16)
                elif vt in ("COMPLEX",):
                    k = stmt.kind or 0
                    if k >= 8:
                        cpp_type = CppFundamentalType("f2c_dcomplex", 16)
                    else:
                        cpp_type = CppFundamentalType("f2c_complex", 8)
                elif vt in ("REAL",):
                    # real*4 → f2c_r4(4), real*8 → f2c_r8(8)
                    k = stmt.kind or 0
                    if k >= 8:
                        cpp_type = CppFundamentalType("f2c_r8", 8)
                    else:
                        cpp_type = CppFundamentalType("f2c_real", ctx.real_width or 4)
                elif vt in ("INTEGER",):
                    k = stmt.kind or 0
                    if k >= 8:
                        cpp_type = CppFundamentalType("f2c_i8", 8)
                    elif k == 2:
                        cpp_type = CppFundamentalType("short", 2)
                    elif k == 1:
                        cpp_type = CppFundamentalType("signed char", 1)
                    else:
                        cpp_type = CppFundamentalType("f2c_integer", ctx.int_width or 4)
                elif vt == "LOGICAL":
                    cpp_type = CppFundamentalType("f2c_logical", 4)
                else:
                    cpp_type = CppFundamentalType("f2c_integer", ctx.int_width or 4)

            # Resolve array type from is_array + dimensions
            if sym.is_array and sym.dimensions:
                extents = []
                for d in sym.dimensions:
                    lo = d.lower if d.lower is not None else 1
                    hi = d.upper if d.upper is not None else 0
                    # Fortran "A(5)" → lower=hi=5 in HIR; fix up: extent is hi
                    if lo == hi and lo > 1:
                        extents.append(str(hi))
                    elif hi > 0:
                        extents.append(str(hi - lo + 1))
                    else:
                        extents.append("0")  # assumed/unknown
                cpp_type = CppArrayType(element_type=cpp_type, extents=extents)

            # Check if the declaration itself has array info; if not, check global_symbols
            # (handles standalone DIMENSION statements not in the HIR)
            has_decl_array = sym.is_array and sym.dimensions
            has_unresolved_dims = has_decl_array and all(
                (d.upper is None or d.upper == 0) for d in sym.dimensions)
            # Check if the declaration itself has array info; if not, check global_symbols
            # (handles standalone DIMENSION statements not in the HIR, and PARAMETER-
            # resolved dimensions that the HIR couldn't resolve, e.g. integer a(ld)
            # where ld is a PARAMETER).
            has_decl_array = sym.is_array and sym.dimensions
            has_unresolved_dims = has_decl_array and all(
                (d.upper is None or d.upper == 0) for d in sym.dimensions)
            is_gs_array = isinstance(cpp_type, CppArrayType)
            gs_can_override = is_gs_array and has_unresolved_dims
            if (not has_decl_array or has_unresolved_dims or gs_can_override) and vname in ctx.global_symbols:
                gs = ctx.global_symbols[vname]
                if gs.is_array and gs.dimensions and (not isinstance(cpp_type, CppArrayType) or has_unresolved_dims):
                    extents = [str(d.upper) if d.upper else "1" for d in gs.dimensions]
                    cpp_type = CppArrayType(element_type=cpp_type.element_type if isinstance(cpp_type, CppArrayType) else cpp_type, extents=extents)
                    sym.is_array = True
                gs = ctx.global_symbols[vname]
                if gs.is_array and gs.dimensions and not isinstance(cpp_type, CppArrayType):
                    extents = [str(d.upper) if d.upper else "1" for d in gs.dimensions]
                    cpp_type = CppArrayType(element_type=cpp_type, extents=extents)
                    sym.is_array = True

            # Check SAVE attribute → static
            global_sym = ctx.global_symbols.get(vname)
            is_save = global_sym and getattr(global_sym, 'is_save', False)

            # Skip EXTERNAL function declarations: variable name matches a known
            # function/subroutine from a different unit.
            hu_names = getattr(self, '_all_unit_names', set())
            if hu_name and vname in hu_names and vname != hu_name:
                continue

            # Skip scalar declarations for Cray pointer pointees that are known
            # to be arrays in global_symbols but declared as scalars.
            # Declare them as array types instead for proper indexing.
            # Skip scalar declarations for Cray pointer pointees that are known
            # to be arrays in global_symbols but declared as scalars.
            # Declare them as array types instead for proper indexing.
            gs_sym = ctx.global_symbols.get(vname) if hasattr(ctx, 'global_symbols') else None
            if gs_sym and getattr(gs_sym, 'is_array', False) and not getattr(sym, 'is_array', False):
                from src.cpp_ir.cpp_types import CppArrayType as CArrType
                gs_dims = getattr(gs_sym, 'dimensions', [])
                if gs_dims:
                    extents = []
                    for d in gs_dims:
                        extents.append(str(d.upper) if d.upper and d.upper > 0 else "0")
                    cpp_type = CArrType(element_type=cpp_type or CppFundamentalType("f2c_integer", 4),
                                       extents=extents)
                else:
                    cpp_type = CArrType(element_type=cpp_type or CppFundamentalType("f2c_integer", 4),
                                       extents=["0"])

 
            # Check if this is a Cray pointer pointee — if so, construct as
            # a non-owning array view from the Cray pointer's value.
            # For pointees whose Cray pointer is a function param, we MUST use
            # a view (the pointer value is only available at runtime). For
            # pointees whose Cray pointer is a local variable, use an owning
            # array and let the fixup code (below) set the Cray pointer to
            # the array's data address.
            cray_ptrmap = getattr(ctx, '_cray_pointer_map', {})
            ptr_name = cray_ptrmap.get(vname, '')
            ptr_is_param = ptr_name and ptr_name in param_names
            if ptr_name and ptr_is_param:
                from src.cpp_ir.cpp_types import CppFundamentalType as _CFT
                from src.cpp_ir.cpp_types import CppArrayType as _CArr
                elem_t = (cpp_type.element_type if isinstance(cpp_type, _CArr)
                          else cpp_type or _CFT("f2c_integer", 4))
                elem_name = (elem_t.name if hasattr(elem_t, 'name') and elem_t.name
                             else "f2c_integer")
                safe_name = _safe_ident(vname)
                # Use extent 0 for assumed-size arrays (view doesn't need size)
                ext = "0"
                if sym.dimensions:
                    for d in sym.dimensions:
                        if d.upper and d.upper > 0:
                            ext = str(d.upper - (d.lower or 1) + 1)
                            break
                decl_str = (f"f2c::arr<{elem_name}, 1> {safe_name}("
                            f"reinterpret_cast<{elem_name}*>("
                            f"static_cast<std::intptr_t>({ptr_name})), "
                            f"std::array<int, 1>{{{ext}}})")
                from src.cpp_ir.cpp_types import CppArrayType as _CArrType
                arr_cpp_type = _CArrType(element_type=_CFT(elem_name, 4), extents=[ext])
                declared[vname] = arr_cpp_type
                stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=decl_str)))
                continue

            is_array = isinstance(cpp_type, CppArrayType)
            init_val = sym.init_value
            init_str = None
            if init_val is not None:
                init_str = self._hir_expr_str(init_val)
            safe_name = _safe_ident(vname)
            # Also avoid Fortran intrinsic function name collisions
            from src.ast_nodes import FORTRAN_INTRINSIC_TO_C as _FITC3, INTRINSIC_NAMES as _IN3
            if vname.upper() in _FITC3 or vname.upper() in _IN3:
                safe_name = f"{vname}_"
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
                args = [_replace_ranges(a, lv) for a in expr.args]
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

        Detects statement functions (Fortran one-line F(x) = expr) where
        the target is an array reference on an undeclared variable.
        Emits them as C++ lambdas.

        Also renames function return value assignments: if the target is the
        function name itself (e.g. `fun = 'x'` in function `fun`), the C++
        return variable uses the mangled name (`fun_`).
        """
        from src.hir.nodes import HirArrayRef, HirSubstringRef, HirVariable
        is_stmt_func = False
        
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
        
        if isinstance(stmt.target, HirArrayRef):
            name = stmt.target.name.lower()
            gs = getattr(self, '_global_symbols', {})
            sym = gs.get(name)
            if sym is None or not getattr(sym, 'is_array', False):
                is_stmt_func = True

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
        
        # Special runtime functions
        if name == "free":
            # Fortran free → f2c::fortran_free
            args = [self._hir_expr_str(a) or "nullptr" for a in stmt.args]
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::fortran_free({', '.join(args)})"))]
        if name in ("flush", "fortran_flush"):
            # Fortran FLUSH(unit) → fflush(fp), UNLESS flush is user-defined
            all_names = getattr(self, '_all_unit_names', set())
            if name not in all_names:
                unit_str = self._hir_expr_str(stmt.args[0]) if stmt.args else "6"
                return [CppExprStmt(expr_obj=CppRawExpr(
                    text=f"fflush(f2c::units().get_fp({unit_str}))"))]
        # Intrinsic subroutine etime → f2c::etime
        if name == "etime":
            args = [self._hir_expr_str(a) or "nullptr" for a in stmt.args]
            arg_strs = []
            for a, arg in zip(stmt.args, args):
                a_gs = ctx.global_symbols.get(a.name.lower()) if hasattr(a, 'name') else None
                if a_gs and getattr(a_gs, 'is_array', False):
                    arg_strs.append(f"{arg}.data()")
                else:
                    arg_strs.append(f"&{arg}" if arg else "nullptr")
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::etime({', '.join(arg_strs)})"))]
        # Intrinsic subroutines: date, time, cpu_time, getenv, system
        if name == "date":
            arg = self._hir_expr_str(stmt.args[0]) if stmt.args else ""
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::date({arg}.data(), {arg}.size())"))]
        if name == "time":
            arg = self._hir_expr_str(stmt.args[0]) if stmt.args else ""
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::time({arg}.data(), {arg}.size())"))]
        if name == "cpu_time":
            arg = self._hir_expr_str(stmt.args[0]) if stmt.args else ""
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::cpu_time({arg})"))]
        if name == "getenv":
            name_str = self._hir_expr_str(stmt.args[0]) if stmt.args else ""
            val_str = self._hir_expr_str(stmt.args[1]) if len(stmt.args) > 1 else ""
            # First arg is a string literal → pass as-is; second is fstring → pass by ref
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::getenv({name_str}, {val_str})"))]
        if name == "exit":
            arg = self._hir_expr_str(stmt.args[0]) if stmt.args else "0"
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"std::exit({arg})"))]
        # Intrinsic subroutine: random_number
        if name == "random_number":
            arg = self._hir_expr_str(stmt.args[0]) if stmt.args else ""
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::random_number({arg})"))]
        # Intrinsic subroutine: date_and_time
        if name == "date_and_time":
            args = [self._hir_expr_str(a) or "" for a in stmt.args]
            arg_strs = []
            for a, arg in zip(stmt.args, args):
                a_gs = ctx.global_symbols.get(a.name.lower()) if hasattr(a, 'name') else None
                if a_gs and getattr(a_gs, 'is_array', False):
                    arg_strs.append(f"{arg}.data()")
                else:
                    arg_strs.append(arg if arg else "0")
            arg_list = ", ".join(arg_strs)
            if not arg_list:
                arg_list = "0"
            return [CppExprStmt(expr_obj=CppRawExpr(
                text=f"f2c::date_and_time({arg_list})"))]
        assumed_char = getattr(ctx, 'assumed_char_params', {}) or {}
        callee_ac = assumed_char.get(name, [])
        ac_set = set(callee_ac)

        # Build call args and track temp vars for CHAR expressions
        extra_stmts: List[CppStatement] = []
        call_args: List[str] = []
        temp_counter = 0

        for i, a in enumerate(stmt.args):
            arg_str = self._hir_expr_str(a)
            if arg_str is None:
                continue
            # CHARACTER*(*) param with expression argument → materialize temp
            if i in ac_set and not self._is_simple_var(a):
                temp_counter += 1
                temp_name = f"_f2c_cat_{temp_counter}"
                extra_stmts.append(CppExprStmt(
                    expr_obj=CppRawExpr(text=f"auto {temp_name} = std::string({arg_str})")))
                call_args.append(f"{temp_name}.data()")
                # Append the hidden f2c_len argument
                call_args.append(f"{temp_name}.size()")
            elif i in ac_set:
                # Simple variable → &var for void* ABI, append length
                call_args.append(self._abi_arg(a, arg_str, ctx))
                char_len = self._get_char_len(a, ctx)
                call_args.append(char_len)
            else:
                # Check if this arg is an EXTERNAL function name or param
                all_names = getattr(self, '_all_unit_names', set())
                current_params = getattr(self, '_current_unit_params', set()) if hasattr(self, '_current_unit_params') else set()
                # Use the raw (non-safe_ident'd) name for function name matching
                raw_arg_name = a.name.lower() if hasattr(a, 'name') else arg_str
                a_sym = ctx.global_symbols.get(raw_arg_name) if hasattr(ctx, 'global_symbols') else None
                if a_sym and getattr(a_sym, 'is_external', False):
                    if raw_arg_name in all_names or (a_sym.cpp_type is not None and raw_arg_name not in current_params):
                        call_args.append(f"reinterpret_cast<void*>(&{raw_arg_name}_)")
                    else:
                        from src.abi.calling import param_void_ptr_name
                        call_args.append(param_void_ptr_name(
                            type('P', (), {'name': raw_arg_name, 'is_void_ptr': True})()))
                elif raw_arg_name in all_names:
                    call_args.append(f"reinterpret_cast<void*>(&{raw_arg_name}_)")
                elif raw_arg_name in getattr(self, '_all_call_targets', set()):
                    is_char_var = False
                    if hasattr(self, '_current_hu'):
                        for hp in self._current_hu.params:
                            if hp.name.lower() == raw_arg_name and hp.is_assumed_char:
                                is_char_var = True
                                break
                    if not is_char_var:
                        assumed = getattr(ctx, 'assumed_char_params', {}) or {}
                        callee_ac_list = assumed.get(name, [])
                        if i in callee_ac_list:
                            is_char_var = True
                    if is_char_var:
                        call_args.append(f"{arg_str}.data()")
                    else:
                        call_args.append(self._abi_arg(a, arg_str, ctx))
                else:
                    # Regular variable or expression — standard void* ABI
                    call_args.append(self._abi_arg(a, arg_str, ctx))

        if not call_args:
            # Subroutine with no arguments: still emit the call
            call_expr = f"F2C_ABI_PROC({name})()"
            call_stmt = CppExprStmt(expr_obj=CppRawExpr(text=call_expr))
            return [call_stmt]

        # Pad call args with nullptr to match function definition (handles both
        # extra actual args and missing args from Fortran calls with mismatched
        # arg counts).  First, extend call args to match the function definition's
        # parameter count; second, use call_arg_counts to also pad for the reverse
        # case (call has more args than definition, handled during definition gen).
        # Use the raw name (without safe_ident) for function matching.
        raw_name = name
        h_units = getattr(self, '_all_hir_units', [])
        if not h_units:
            h_units = getattr(ctx, 'hir_units', [])
        func_hu = next((hu for hu in h_units if hu.name.lower() == raw_name), None)
        if func_hu:
            expected_params = len(func_hu.params)
            if expected_params > len(call_args):
                for _ in range(len(call_args), expected_params):
                    call_args.append("nullptr")
        call_counts = getattr(ctx, 'call_arg_counts', {}) or {}
        max_args = call_counts.get(raw_name, -1)
        if max_args > len(call_args):
            for _ in range(len(call_args), max_args):
                call_args.append("nullptr")

        call_expr = f"F2C_ABI_PROC({name})({', '.join(call_args)})"

        # Check: is the callee an EXTERNAL function pointer (dummy argument)?
        # If the name is a parameter of the current function but NOT a known
        # function (not in _all_unit_names), call via the parameter directly.
        current_params = getattr(self, '_current_unit_params', set()) if hasattr(self, '_current_unit_params') else set()
        gs = getattr(ctx, 'global_symbols', {})
        callee_sym = gs.get(name)
        if name not in self._all_unit_names and name in current_params:
            # Dummy argument used as subroutine call — call via the function pointer
            # Use the void_ptr_name (_p_{param}) since no local deref is generated
            from src.abi.calling import param_void_ptr_name
            ptr_name = param_void_ptr_name(CppParam(name=name, type=CppFundamentalType("void", 0), is_void_ptr=True))
            call_expr = f"(*reinterpret_cast<void(*)({', '.join(['void*'] * max(len(call_args), 1))})>({ptr_name}))({', '.join(call_args)})"
        elif name not in self._all_unit_names and callee_sym and getattr(callee_sym, 'is_external', False):
            # EXTERNAL function passed as dummy argument — call via parameter
            from src.abi.calling import param_void_ptr_name
            ptr_name = param_void_ptr_name(CppParam(name=name, type=CppFundamentalType("void", 0), is_void_ptr=True))
            call_expr = f"(*reinterpret_cast<void(*)({', '.join(['void*'] * max(len(call_args), 1))})>({ptr_name}))({', '.join(call_args)})"
        call_stmt = CppExprStmt(expr_obj=CppRawExpr(text=call_expr))
        if extra_stmts:
            stmts = [CppCompound(stmts=extra_stmts + [call_stmt])]
        else:
            stmts = [call_stmt]
        return stmts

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

    @staticmethod
    def _get_char_len(expr, ctx) -> str:
        """Get the CHARACTER length for a HIR expression argument."""
        from src.hir.nodes import HirVariable
        from src.cpp_ir.cpp_types import CppStringType
        if isinstance(expr, HirVariable):
            sym = ctx.global_symbols.get(expr.name.lower())
            if sym and sym.cpp_type:
                if hasattr(sym.cpp_type, 'length') and sym.cpp_type.length > 0:
                    return str(sym.cpp_type.length)
            # Fallback to PARAMETER globals
            param_globals = getattr(ctx, 'param_globals', None) or []
            for vn, pt, _ in param_globals:
                if vn == expr.name.lower():
                    if hasattr(pt, 'length') and pt.length > 0:
                        return str(pt.length)
                    return "1"
        return "1"

    @staticmethod
    def _abi_arg(expr, arg_str: str, ctx) -> str:
        """Convert a call argument to void* ABI form.
        Scalars/fstrings → &var   (address for void*)
        Arrays           → .data() (pointer to element storage)
        fstring_views    → .data() (pointer to underlying char buffer)
        Literals/exprs   → f2c_arg(x) (wrapped for void* conversion)
        """
        from src.hir.nodes import HirVariable, HirSubstringRef
        from src.cpp_ir.cpp_types import CppArrayType, CppStringType
        from src.abi.mangle import safe_ident
        # Array slice → pass .data() (pointer to element storage)
        if isinstance(expr, HirSubstringRef):
            return f"{arg_str}.data()"
        if isinstance(expr, HirVariable):
            safe_name = safe_ident(expr.name.lower())
            sym = ctx.global_symbols.get(expr.name.lower())
            is_string = False
            if sym:
                if getattr(sym, 'is_array', False) or isinstance(getattr(sym, 'cpp_type', None), CppArrayType):
                    local_arrays = getattr(ctx, '_local_array_names', set())
                    if expr.name.lower() in local_arrays:
                        return f"{arg_str}.data()"
                # fstring_view → pass raw .data() for void* ABI
                if isinstance(getattr(sym, 'cpp_type', None), CppStringType):
                    is_string = True
            # Check if this is an assumed-char function parameter (CHARACTER*(*))
            if not is_string:
                assumed_char = getattr(ctx, 'assumed_char_params', {}) or {}
                hu_list = getattr(ctx, 'hir_units', None) or []
                for callee, indices in assumed_char.items():
                    for idx in indices:
                        for hu in hu_list:
                            if idx < len(hu.params):
                                pname = hu.params[idx].name.lower()
                                if pname == expr.name.lower():
                                    is_string = True
                                    break
                        if is_string:
                            break
                    if is_string:
                        break
                    for idx in indices:
                        for hu in hu_list:
                            if idx < len(hu.params):
                                pname = hu.params[idx].name.lower()
                                if pname == expr.name.lower():
                                    is_string = True
                                    break
                        if is_string:
                            break
                    if is_string:
                        break
            if is_string:
                return f"{arg_str}.data()"
            return f"&{safe_name}"
        # Non-variable: wrap in f2c_arg for void* conversion
        return f"f2c_arg({arg_str})"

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
            for a in node.args: self._collect_func_calls(a, result)
        # Debug: print any HirArrayRef with name added as call
        from src.hir.nodes import HirArrayRef
        if isinstance(node, HirArrayRef) and node.name.lower() not in result:
            pass  # not a call target

    def _build_common_data_prelude(self, ctx: PassContext) -> List[CppStatement]:
        """Build COMMON DATA initialization statements for main()."""
        common_data = getattr(ctx, '_common_data_init', None)
        if not common_data:
            return []
        stmts = []
        for vname, val_str in common_data.items():
            stmts.append(CppExprStmt(
                expr_obj=CppRawExpr(text=f"{vname} = {val_str}")))
        return stmts

    def _count_func_call_args(self, hu, result: dict):
        """Count function call arguments from HIR expressions."""
        from src.hir.nodes import HirFunctionCall
        def _scan(n):
            if isinstance(n, HirFunctionCall):
                name = n.name.lower()
                cnt = len(n.args)
                if name not in result or cnt > result[name]:
                    result[name] = cnt
            if hasattr(n, 'args'):
                for a in n.args:
                    _scan(a)
            if hasattr(n, 'body') and isinstance(n.body, list):
                for s in n.body: _scan(s)
            if hasattr(n, 'then_body') and isinstance(n.then_body, list):
                for s in n.then_body: _scan(s)
            if hasattr(n, 'else_body') and isinstance(n.else_body, list):
                for s in n.else_body: _scan(s)
            if hasattr(n, 'target'): _scan(n.target)
            if hasattr(n, 'value'): _scan(n.value)
            if hasattr(n, 'start'): _scan(n.start)
            if hasattr(n, 'end'): _scan(n.end)
        for s in hu.body:
            _scan(s)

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

        # Check if the loop has a GOTO that exits to outside the loop body.
        # If so, hoist the loop variable to function scope so it's accessible
        # at the target label.
        has_exit_goto = False
        def _check_exit_goto(stmts):
            nonlocal has_exit_goto
            for s in stmts:
                if isinstance(s, CppGoto):
                    has_exit_goto = True
                    return
                if hasattr(s, 'body') and isinstance(s.body, list):
                    _check_exit_goto(s.body)
                if hasattr(s, 'then_body') and isinstance(s.then_body, list):
                    _check_exit_goto(s.then_body)
                if hasattr(s, 'else_body') and isinstance(s.else_body, list):
                    _check_exit_goto(s.else_body)
        _check_exit_goto(body)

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
                indices = [self._hir_expr_to_dict(a) for a in expr.args]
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
                    a_str = self._hir_expr_str(a) or ""
                    arg_strs.append(a_str)
                    # Add hidden CHARACTER length if needed
                    from src.cpp_ir.cpp_types import CppFundamentalType as _CFT3
                # Try void* ABI (one void* per arg)
                void_args = [f"f2c_arg({s})" if s else "nullptr" for s in arg_strs]
                return f"(*reinterpret_cast<f2c_real(*)({', '.join(['void*'] * max(len(void_args), 1))})>({ptr_name}))({', '.join(void_args)})"
            # External character function: return the C++ expression string directly,
            # which _transform_io_item handles as a raw string (bypassing expr_str).
            all_unit_names = getattr(self, '_all_unit_names', set())
            if expr.name.lower() in all_unit_names:
                arg_strs = []
                for a in expr.args:
                    a_str = self._hir_expr_str(a)
                    gs = getattr(self, '_global_symbols', {})
                    a_gs = gs.get(a_str) if a_str else None
                    if a_gs and getattr(a_gs, 'is_array', False):
                        arg_strs.append(f"{a_str}.data()")
                    else:
                        arg_strs.append(f"f2c_arg({a_str})")
                func_call = f"F2C_ABI_PROC({expr.name.lower()})({', '.join(arg_strs)})"
                return func_call  # raw string — _transform_io_item returns it as-is
            # Statement function: use the raw C++ expression (no mangling)
            stmt_funcs = getattr(self, '_stmt_func_names', set())
            if expr.name.lower() in stmt_funcs:
                from src.abi.mangle import safe_ident as _safe_id2
                arg_strs2 = [self._hir_expr_str(a) or "" for a in expr.args]
                return f"{_safe_id2(expr.name.lower())}({', '.join(arg_strs2)})"
            return {"__type__": "FunctionCall", "name": expr.name,
                    "args": [self._hir_expr_to_dict(a) for a in expr.args],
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
            from src.cpp_ir.cpp_types import CppStringType as _CST
            lo = self._hir_expr_str(expr.start)
            hi = self._hir_expr_str(expr.end)
            # Check if the variable is a CHARACTER variable (not an array of chars)
            gs = getattr(self, '_global_symbols', {})
            sym = gs.get(expr.name.lower())
            is_char = False
            if sym and sym.cpp_type:
                is_char = isinstance(sym.cpp_type, _CST) and not getattr(sym, 'is_array', False)
            if not is_char:
                # Also check for array of CppStringType (element type is string)
                if sym and sym.cpp_type:
                    from src.cpp_ir.cpp_types import CppArrayType
                    if isinstance(sym.cpp_type, CppArrayType) and isinstance(getattr(sym.cpp_type, 'element_type', None), _CST):
                        is_char = False  # Array of strings → not a scalar character
                # Check if the variable is an fstring_view (assumed-char param)
                if not is_char:
                    assumed = getattr(self, '_global_assumed_char', {})
                    for callee, indices in assumed.items():
                        for idx in indices:
                            hu = getattr(self, '_current_hu', None)
                            if hu and idx < len(hu.params) and hu.params[idx].name.lower() == expr.name.lower():
                                is_char = True
                                break
                        if is_char:
                            break
            if not is_char:
                # Also check _current_hu params
                for hp in (getattr(self, '_current_hu', None) and self._current_hu.params or []):
                    if hp.name.lower() == expr.name.lower() and hp.is_assumed_char:
                        is_char = True
                        break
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

            # Intrinsic function → use C++ name
            if expr.is_intrinsic:
                args_raw = [self._hir_expr_str(a) or "" for a in expr.args]
                from src.ast_nodes import FORTRAN_INTRINSIC_TO_C
                c_name = FORTRAN_INTRINSIC_TO_C.get(expr.name.upper())
                if c_name == "strlen":
                    # LEN(string) where string is assumed-char → string.len()
                    if expr.args:
                        a_name = expr.args[0].name.lower() if hasattr(expr.args[0], 'name') else None
                        if a_name:
                            a_sym = gs.get(a_name)
                            from src.cpp_ir.cpp_types import CppStringType
                            is_char = a_sym and isinstance(a_sym.cpp_type, CppStringType)
                            if not is_char:
                                # Check assumed_char_params: name at index 0 is assumed char
                                assumed = getattr(self, '_global_assumed_char', {})
                                for callee, indices in assumed.items():
                                    for idx in indices:
                                        hu = getattr(self, '_current_hu', None)
                                        if hu and idx < len(hu.params) and hu.params[idx].name.lower() == a_name:
                                            is_char = True
                                            break
                                    if is_char:
                                        break
                            if is_char:
                                return f"{args_raw[0]}.len()"
                    return f"strlen({', '.join(args_raw)})"
                if c_name:
                    return f"{c_name}({', '.join(args_raw)})"
                return f"{name}({', '.join(args_raw)})"

            # Check if this is actually an array access
            if sym and getattr(sym, 'is_array', False):
                args_raw = [self._hir_expr_str(a) or "0" for a in expr.args]
                has_vector_arg = False
                for a in expr.args:
                    a_name = a.name.lower() if hasattr(a, 'name') else None
                    if a_name and gs.get(a_name) and getattr(gs.get(a_name), 'is_array', False):
                        has_vector_arg = True
                        break
                if has_vector_arg:
                    return f"f2c::vector_subscript({name}, {', '.join(args_raw)})"
                return f"{name}({', '.join(args_raw)})"

            # Build args: insert hidden CHARACTER length params for assumed-char callees
            assumed_char = getattr(self, '_global_assumed_char', {})
            callee_ac = assumed_char.get(name, [])
            ac_set = set(callee_ac)
            args_with_len = []
            is_stmt_func = name in getattr(self, '_stmt_func_names', set())
            for i, a in enumerate(expr.args):
                arg_str = self._hir_expr_str(a) or ""
                is_string_arg = False
                if arg_str:
                    a_gs = gs.get(a.name.lower()) if hasattr(a, 'name') else None
                    if a_gs and getattr(a_gs, 'is_array', False):
                        args_with_len.append(f"{arg_str}.data()")
                    elif is_stmt_func:
                        args_with_len.append(arg_str)  # statement function: plain args
                    else:
                        # Check if argument is an fstring_view (CHARACTER*(*) param)
                        if hasattr(a, 'name'):
                            a_vname = a.name.lower()
                            from src.cpp_ir.cpp_types import CppStringType as _CST
                            a_vsym = gs.get(a_vname)
                            is_string_arg = a_vsym and isinstance(a_vsym.cpp_type, _CST)
                            if not is_string_arg:
                                # Check assumed_char_params
                                assumed = getattr(self, '_global_assumed_char', {})
                                for callee_s, indices_s in assumed.items():
                                    if callee_s == name:
                                        pass  # already handled by ac_set
                                    for idx_s in indices_s:
                                        hu = getattr(self, '_current_hu', None)
                                        if hu and idx_s < len(hu.params) and hu.params[idx_s].name.lower() == a_vname:
                                            is_string_arg = True
                                            break
                                    if is_string_arg:
                                        break
                            if is_string_arg:
                                args_with_len.append(f"{arg_str}.data()")
                            else:
                                args_with_len.append(f"f2c_arg({arg_str})")
                else:
                    args_with_len.append("nullptr")
                # Add hidden CHARACTER*(*) length parameter (skip if arg is fstring_view)
                if i in ac_set and not is_string_arg:
                    if hasattr(a, 'name'):
                        a_sym = gs.get(a.name.lower())
                        from src.cpp_ir.cpp_types import CppStringType
                        if a_sym and isinstance(a_sym.cpp_type, CppStringType) and hasattr(a_sym.cpp_type, 'length'):
                            args_with_len.append(str(a_sym.cpp_type.length))
                        elif a_sym and isinstance(a_sym.cpp_type, CppStringType):
                            args_with_len.append("0")
                        else:
                            args_with_len.append("0")
                    else:
                        args_with_len.append("0")

            # Statement function (not in global_symbols) → plain call
            if sym is None and name in getattr(self, '_stmt_func_names', set()):
                return f"{_safe_ident(name)}({', '.join(args_with_len)})"
            # Check if this function name is actually a subroutine ENTRY
            # (ENTRY of SUBROUTINE → void return, wrap as comma expr returning 0)
            if self._is_subroutine_entry(name):
                return f"(F2C_ABI_PROC({name})({', '.join(args_with_len)}), 0)"
            # Check if this is a function pointer parameter (EXTERNAL dummy argument).
            current_params = getattr(self, '_current_unit_params', set()) if hasattr(self, '_current_unit_params') else set()
            if name in current_params:
                from src.abi.calling import param_void_ptr_name as _pvn
                ptr_name = _pvn(CppParam(name=name, type=CppFundamentalType("void", 0), is_void_ptr=True))
                return f"(*reinterpret_cast<f2c_real(*)(void*)>({ptr_name}))({', '.join(args_with_len)})"
            # Function call — use ABI mangling (all HirFunctionCalls are function references)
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
        import re as _re
        
        lit_type = expr.lit_type.upper() if expr.lit_type else "INTEGER"
        value = expr.value
        if lit_type in ("INTEGER",):
            v = str(value)
            # Strip Fortran kind suffix: 42_i4, 100_i8
            v = _re.sub(r'_[a-zA-Z_]\w*$', '', v)
            return v
        elif lit_type in ("REAL", "DOUBLE"):
            v = str(value)
            # Strip Fortran kind suffix: 1.0_sp, 2.0_dp
            v = _re.sub(r'_[a-zA-Z_]\w*$', '', v)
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
                        raw = _re.sub(r'_[a-zA-Z_]\w*$', '', raw)
                        return raw
                    raw = str(v)
                    raw = _re.sub(r'_[a-zA-Z_]\w*$', '', raw)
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
            # Hollerith constant: Ntext → f2c::hollerith<T>("text")
            h_str = str(value)
            import re as _re
            m = _re.match(r'(\d+)(.*)', h_str)
            if m:
                count = int(m.group(1))
                raw = m.group(2)
                # Strip the Hollerith marker letter (H/h)
                if raw and raw[0].upper() == 'H':
                    raw = raw[1:]
                # Truncate or pad to exactly count characters
                text = raw[:count].ljust(count)
                # Determine the integer type size based on the hollerith length
                int_size = 4  # default for i4
                return f"f2c::hollerith<f2c_integer>(\"{text}\")"
            return str(value)
        return str(value)
