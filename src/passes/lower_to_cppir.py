"""
HIR → CppIR lowering pass — thin orchestration layer.

Delegates all lowering logic to ``src.lowering.*`` modules:
  - expr_hir.py   — HIR expression → CppExpression
  - stmt_hir.py   — HIR statement → CppStatement
  - call_hir.py   — HIR call → CppStatement (with ABI wrapping)
  - decl_hir.py   — implicit declaration generation
  - common_hir.py — COMMON block bindings

This pass ONLY handles:
  - Iterating HIR units and building CppTranslationUnit
  - Assembling final CppFunction from lowered body + params
  - ENTRY point lowering via delegation to src.lowering.entry_hir
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any, Set
import sys, os, re

from src.passes.infrastructure import Pass, PassContext, PassResult, is_void_cpp_type
from src.diagnostics import DiagnosticCollector, SourceLocation
from src.cpp_ir.nodes import (CppTranslationUnit, CppExternBlock,
    CppFunction, CppParam, CppStatement, CppVarDecl, CppExprStmt,
    CppCompound, CppFor, CppWhile, CppIf, CppGoto, CppReturn, CppGlobalVar,
    CppCommonBlock, CppStructDef, CppLabel, CppSwitch, CppCase, CppLambda)
from src.cpp_ir.cpp_types import (CppFundamentalType, CppType,
    CppArrayType, CppStringType, CppNamedType, CppReferenceType,
    CppTemplateType, KIND_COMMON_REF)
from src.cpp_ir.expressions import CppBinaryOp, CppVariableRef, CppLiteral, CppF2CCommonBind
from src.cpp_ir.emitter import emit_abi_func_name, emit_fwd_decl
from src.abi.mangle import safe_ident as _safe_ident
from src.type_mapping import arr_type_name

# ── New lowering modules ──
from src.lowering.expr_hir import lower_expr, LowerContext, expr_to_str
from src.lowering.stmt_hir import lower_stmt as _lower_stmt
from src.lowering.call_hir import lower_call as _lower_call
from src.lowering.decl_hir import build_implicit_decls as _build_implicit_decls
from src.lowering.common_hir import build_common_bindings as _build_common_bindings
from src.lowering.common_hir import collect_unit_common_order as _collect_unit_common_order
from src.lowering.io_hir import lower_io as _lower_io
from src.passes.hir_utils import collect_hir_var_names


_INT_RE = re.compile(r'^[+-]?\d+$')


def _try_int(s) -> Optional[int]:
    """Parse ``s`` as a plain integer literal, or return None if symbolic."""
    if isinstance(s, bool):
        return None
    if isinstance(s, int):
        return s
    if isinstance(s, str) and _INT_RE.match(s.strip()):
        return int(s)
    return None


def _fortran_to_cpp_string(s: str) -> str:
    """Convert a Fortran character literal to a C++ string literal.

    Handles single-quoted Fortran strings: strips outer quotes,
    collapses doubled quotes, and wraps in C++ double quotes.
    Returns the original string if it doesn't look like a Fortran literal.
    """
    if len(s) < 2:
        return s
    # Single-quoted Fortran literal: 'hello' → "hello"
    if s[0] == "'" and s[-1] == "'":
        inner = s[1:-1]
        # Collapse doubled single quotes: it''s → it's
        inner = inner.replace("''", "'")
        # Escape backslashes, double quotes
        inner = inner.replace("\\", "\\\\")
        inner = inner.replace('"', '\\"')
        return f'"{inner}"'
    # Double-quoted Fortran literal: "hello" → "hello" (same in C++)
    if s[0] == '"' and s[-1] == '"':
        return s
    return s


def _build_struct_type_map(ctx_pass) -> Dict[str, List[str]]:
    """Build ``{struct_name: [member_name, ...]}`` from ``ctx_pass.struct_defs``."""
    result: Dict[str, List[str]] = {}
    sd_dict = ctx_pass.struct_defs or {}
    for file_defs in sd_dict.values():
        for sd in file_defs:
            result[sd.name] = [m.name for m in sd.members]
    return result


class LowerToCppIRPass(Pass):
    """Orchestrate HIR → CppIR lowering via delegation to src.lowering.* modules.

    This class is now a thin orchestration layer.  All expression, statement,
    declaration, and COMMON lowering logic lives in ``src/lowering/``.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: (parse_result, List[CppTranslationUnit])
    """

    name = "lower-to-cppir"
    description = "Lower Fortran AST to CppIR via src.lowering.* modules"
    input_type = dict
    output_type = dict
    requires: Set[str] = {
        "hir_units", "global_symbols", "common_blocks_ir", "file_common_blocks", "equiv_groups",
        "flow_info", "param_globals", "file_includes", "struct_defs",
        "stmt_func_names", "implicit_types", "module_vars", "module_use_map",
        "module_proc_map", "module_rename_map",
        "_external_fwd_decls", "format_labels",
        "call_arg_counts", "blockdata_inits", "blockdata_constructors",
        "callee_signatures", "entry_names",
    }
    produces: Set[str] = {"_cpp_units", "_shared_headers", "_lower_errors", "_common_data_init", "_local_data_inits"}

    def __init__(self):
        self._dc = DiagnosticCollector()
        # Per-unit LowerContext cache.  The per-unit lowering state
        # (unit name, params, ENTRY names, flow, ...) is set once at the
        # start of each unit and does not change while its body is lowered,
        # so rebuilding the context per statement is wasted work.  The cache
        # is invalidated at every unit/context switch and whenever
        # ``_stmt_func_names`` mutates mid-unit (see _lower_hir_assign).
        self._lctx_cache: Optional[LowerContext] = None
        self._lctx_cache_dirty: bool = False

    def _invalidate_lctx(self) -> None:
        """Discard the per-unit LowerContext cache.

        Call whenever the per-unit lowering context (_current_unit_name,
        params, ENTRY names, ...) changes, so the next _build_lower_ctx
        rebuilds with the fresh context.
        """
        self._lctx_cache = None
        self._lctx_cache_dirty = False

    # ── LowerContext builder ─────────────────────────────────────────

    def _build_lower_ctx(self) -> LowerContext:
        """Return the LowerContext for the current unit, cached per unit."""
        if self._lctx_cache is not None and not self._lctx_cache_dirty:
            return self._lctx_cache
        ctx = self._build_lower_ctx_uncached()
        self._lctx_cache = ctx
        self._lctx_cache_dirty = False
        return ctx

    def _build_lower_ctx_uncached(self) -> LowerContext:
        """Build an immutable LowerContext from current Pass state.

        Called at the start of lowering each unit/entry, so the context
        always reflects the correct current unit name, params, etc.
        """
        ctx_pass: PassContext = getattr(self, '_ctx', None)
        # Flow analysis — assigned GOTO label targets
        assigned_targets: Dict[str, Set[int]] = {}
        unit_flow = getattr(self, '_unit_flow', None)
        if unit_flow:
            assigned_targets = getattr(unit_flow, 'assigned_targets', {})
        cur_unit = getattr(self, '_current_unit_name', '')
        cur_file_id = getattr(self, '_current_file_id', '')
        cur_result_name = getattr(self, '_current_result_name', '')

        fmt_labels = (ctx_pass.format_labels or {}).get(cur_unit, {})
        if not fmt_labels:
            _parent_unit_fmt = getattr(self, '_current_parent_unit_name', '')
            if _parent_unit_fmt:
                fmt_labels = (ctx_pass.format_labels or {}).get(_parent_unit_fmt, {})

        return LowerContext(
            unit_name=cur_unit,
            file_id=cur_file_id,
            parent_unit_name=getattr(self, '_current_parent_unit_name', ''),            result_name=cur_result_name,
            entry_names=getattr(self, '_current_entry_names', set()).copy(),
            optional_params=getattr(self, '_current_optional_params', set()).copy(),
            unit_param_names=getattr(self, '_current_unit_param_names', set()).copy(),
            global_symbols=getattr(self, '_global_symbols', {}),
            all_hir_units=getattr(self, '_all_hir_units', []),
            stmt_func_names=getattr(self, '_stmt_func_names', set()).copy(),
            contained_names=getattr(self, '_current_contained_names', set()).copy(),
            cray_pointer_names=ctx_pass.cray_pointer_names,
            call_arg_counts=ctx_pass.call_arg_counts,
            int_width=ctx_pass.int_width,
            real_width=ctx_pass.real_width,
            fortran_compiler=ctx_pass.fortran_compiler,
            has_alt_return=getattr(self, '_current_has_alt_return', False),
            param_globals=ctx_pass.param_globals or [],
            assigned_targets=assigned_targets,
            assign_label_codes=getattr(unit_flow, 'assign_label_codes', {}) or {},
            struct_types=_build_struct_type_map(ctx_pass),
            format_labels=fmt_labels,
            module_proc_map=ctx_pass.module_proc_map or {},
            module_rename_map=ctx_pass.module_rename_map or {},
            implicit_types=ctx_pass.implicit_types or {},
            callee_signatures=ctx_pass.callee_signatures or {},
            subroutine_entry_names=ctx_pass.entry_names or set(),
            assumed_char_returns=ctx_pass.assumed_char_returns,
            array_result_functions=ctx_pass.array_result_functions or set(),
        )

    # ── Analysis: survey HIR units before lowering ────────────────────

    def _survey_units(self, ctx: PassContext, h_units: list):
        """Pre-lowering survey: cache HIR units and resolve ABI name collisions.

        All unit names / per-unit call targets / shadowed variables live on
        the scoped symbol table (SymbolCollector annotates ``used_as_function``
        / ``used_as_variable`` per unit scope) — nothing here re-derives them
        from the HIR.
        """
        self._all_hir_units = h_units

        # ── Resolve shadowed-variable collisions with ABI function names ──
        # When a variable that shadows a procedure name has a safe_ident
        # (e.g. "case" → "case_" because "case" is a C++ keyword) colliding
        # with a procedure's ABI-mangled name, rename the variable with a
        # "_var" suffix to avoid the collision.
        gs = ctx.global_symbols
        abi_proc_names = {emit_abi_func_name(n) for n in gs.procedure_names()}
        for _n, _sym in gs.items_global():
            if _sym.is_external:
                abi_proc_names.add(emit_abi_func_name(_n))
        entry_names_by_unit: Dict[str, Set[str]] = {}
        for _hu in h_units:
            _ens = {e.name.lower() for e in _hu.entries}
            if _ens:
                entry_names_by_unit.setdefault(_hu.name.lower(), set()).update(_ens)
            for _c in getattr(_hu, 'contains', []):
                _cens = {e.name.lower() for e in _c.entries}
                if _cens:
                    entry_names_by_unit.setdefault(_c.name.lower(), set()).update(_cens)
        for _uname, _var_name, _sym in gs.items_each_scope():
            if not _uname:
                continue
            if _var_name == _uname or _var_name in entry_names_by_unit.get(_uname, set()):
                continue
            if not _sym.used_as_variable or _sym.used_as_function:
                continue
            if not (gs.is_function(_var_name)
                    or (gs.lookup_global(_var_name) is not None
                        and gs.lookup_global(_var_name).is_external)):
                continue
            _safe_name = _safe_ident(_var_name)
            if _safe_name in abi_proc_names and _sym.cpp_name:
                _sym.cpp_name = _safe_name + "var"

    # ── run ──────────────────────────────────────────────────────────

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        self._ctx = ctx  # preserved for _build_lower_ctx

        # ── Direct HIR lowering (ONLY path) ──
        hir_units = ctx.hir_units or None
        if not hir_units:
            self._dc.error("E040", "No HIR units available — cannot lower",
                           SourceLocation(file="<pipeline>"))
            ctx._cpp_units = []
            ctx._shared_headers = {}
            ctx._lower_errors = [("<pipeline>", "No HIR units")]
            return PassResult.failure(self._dc, partial_output=input_data)

        cpp_units, errors = self._lower_hir_units(ctx, input_data)

        if errors:
            for sp, err in errors:
                self._dc.error("E030", f"Lowering failed for {sp}: {err}",
                               SourceLocation(file=sp))

        # ── Fix COMMON block sizes for symbolic (PARAMETER-referenced) dims ──
        _cb_param_map = {}
        for _pn, _pt, _pi in (ctx.param_globals or []):
            if _pi:
                _iv = _try_int(_pi)
                if _iv is not None:
                    _cb_param_map[_pn.lower()] = _iv
        if _cb_param_map:
            for _cb in (ctx.common_blocks_ir or []):
                if not hasattr(_cb, 'members'):
                    continue
                _new_total = 0
                _fixed = False
                for _m in _cb.members:
                    _elem_sz = getattr(_m.type, 'size', 0)
                    if _elem_sz <= 0:
                        _elem_sz = 4
                    _count = 1
                    _new_extents = []
                    for _e in _m.array_extents:
                        _ev = _try_int(_e)
                        if _ev is not None:
                            _count *= _ev
                            _new_extents.append(str(_ev))
                        else:
                            _resolved = _cb_param_map.get(_e.lower())
                            if _resolved is not None:
                                _count *= _resolved
                                _new_extents.append(str(_resolved))
                                _fixed = True
                            else:
                                _new_extents.append(_e)
                    _new_total += _elem_sz * _count
                    if _fixed:
                        _m.array_extents = _new_extents
                if _fixed and _new_total > _cb.size:
                    _cb.size = _new_total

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
            # Extract BD-initialized COMMON block names from BlockDataPass
            bd_inits = ctx.blockdata_inits
            bd_blocks = {entry.get("common_name", "") for entry in bd_inits}
            shared["common_blocks.h"] = emitter.emit_common_blocks_header(uq)
            shared["common_blocks.cpp"] = emitter.emit_common_blocks_source(uq, bd_blocks)

        ctx._cpp_units = cpp_units
        ctx._shared_headers = shared
        ctx._lower_errors = errors
        if errors:
            return PassResult.failure(self._dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=self._dc)

    # ── Path 1: Direct HIR lowering ──────────────────────────────────

    def _lower_hir_units(self, ctx: PassContext, input_data: dict
                         ) -> tuple:  # (List[CppTranslationUnit], errors)
        """Lower HIR units directly to CppIR, bypassing the transformer."""
        from src.cpp_ir.validation import validate_translation_unit

        cpp_units: List[CppTranslationUnit] = []
        errors = []

        # ── Phase 1: Survey — collect names, call targets, group by file ──
        h_units = ctx.hir_units
        self._survey_units(ctx, h_units)

        # Group units by source file
        file_units: Dict[str, List] = {}
        for hu in h_units:
            sf = hu.source_file or "_unknown_"
            file_units.setdefault(sf, []).append(hu)

        # ── Phase 2: Lower each file → CppTranslationUnit ──
        from src.hir.nodes import HirUnitKind as _HirUnitKind
        for source_path, units in file_units.items():
            base = os.path.splitext(os.path.basename(source_path))[0]

            # ── Map file_id → source_path from ctx.hir_units ──
            file_id = ""
            for hu in ctx.hir_units:
                if hu.source_file == source_path:
                    file_id = hu.file_id
                    break

            extern_blocks = []
            global_vars = []
            common_refs = []
            includes = []  # header includes are structural (hardcoded in emitter)
            cpp_includes = list(ctx.file_includes.get(file_id, {}).get('includes', []))
            forward_decls = list(ctx.file_includes.get(file_id, {}).get('forward_decls', []))
            # COMMON blocks owned by THIS file (per-file view precomputed by
            # CommonLoweringPass — LLVM-style analysis output, lookup here):
            # a unit with no COMMON statements must not emit project-wide
            # COMMON storage declarations (gap_alg01_2).
            file_common_blocks = list((ctx.file_common_blocks or {}).get(file_id, []))
            # Add common_blocks.h if this file has COMMON blocks
            local_commons_all = file_common_blocks
            if local_commons_all and '"common_blocks.h"' not in cpp_includes:
                cpp_includes.append('"common_blocks.h"')
            struct_defs = list(ctx.struct_defs.get(file_id, []))
            file_level_static_vars: List[CppGlobalVar] = []

            for hu in units:
                try:
                    # Get EQUIVALENCE groups for this unit
                    equiv_groups = []
                    eq_map = ctx.equiv_groups or {}
                    for (fid, uname), groups in eq_map.items():
                        if fid == file_id and uname.lower() == hu.name.lower():
                            equiv_groups = groups
                            break

                    # Get COMMON blocks (CppCommonBlock objects from CommonLoweringPass)
                    # — this file's own blocks, not the project-wide list.
                    local_commons = list(file_common_blocks)

                    if hu.kind == _HirUnitKind.BLOCK_DATA:
                        continue  # not callable — DATA init emitted as constructor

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

            file_constructors = (ctx.blockdata_constructors or {}).get(
                os.path.normpath(source_path), [])
            if not extern_blocks and not file_constructors:
                errors.append((source_path, "HIR lowering produced no functions"))
                continue

            # Build forward declarations from all generated functions
            from src.abi.calling import param_void_ptr_name
            seen_fwd = set()
            seen_fwd_names = set()  # track function names for dedup
            for block in extern_blocks:
                for func in block.functions:
                    if func.is_program:
                        continue
                    sig = emit_fwd_decl(func, param_void_ptr_name)
                    if sig and sig not in seen_fwd:
                        forward_decls.append(sig)
                        seen_fwd.add(sig)
                        # Extract function name for dedup (e.g. "F2C_ABI_PROC(show)" from "void F2C_ABI_PROC(show)(...);")
                        m = re.search(r'F2C_ABI_PROC\((\w+)\)', sig)
                        fname = m.group(1) if m else ''
                        if fname:
                            seen_fwd_names.add(fname)

            # Pre-computed external/cross-file forward decls (from ForwardDeclPass)
            curr_source_normalized = os.path.normpath(source_path)
            ext_decls = ctx._external_fwd_decls.get(curr_source_normalized, [])
            # Build set of already-included header base names — these provide
            # properly-typed declarations (emit_fwd_decl), so redundant
            # void*-based ABI decls (emit_abi_fwd_decl) would conflict.
            func_def_file = ctx.func_def_file or {}
            file_id_to_header = ctx.file_id_to_header or {}
            included_headers = {inc.strip('"') for inc in includes}
            for decl in ext_decls:
                if decl not in seen_fwd:
                    # Normalize F2C_ABI_PROC(name) → name for dedup
                    m = re.search(r'F2C_ABI_PROC\((\w+)\)', decl)
                    decl_fname = m.group(1) if m else ''
                    if decl_fname and decl_fname in seen_fwd_names:
                        continue
                    # Skip if this function's definition header is already included
                    # (the properly-typed decl from that header is authoritative)
                    if decl_fname:
                        def_fid = func_def_file.get(decl_fname)
                        if def_fid:
                            def_hdr = file_id_to_header.get(def_fid, "")
                            if def_hdr in included_headers:
                                continue
                    forward_decls.append(decl)
                    seen_fwd.add(decl)

            # ── PARAMETER constants → file-scope globals ──
            # Use extern globals (not constexpr) so &param yields non-const
            # void* for Fortran ABI compatibility.  The definition goes in
            # the .cpp file, the extern declaration in the .h file.
            # Must come BEFORE SAVE statics that reference PARAMETER names
            # to avoid static initialization order fiasco.
            param_globals = ctx.param_globals or []
            param_def_source = ctx.param_def_source or {}
            # Which PARAMETER names does THIS file's units actually reference?
            file_param_refs: Set[str] = set()
            for _u in units:
                file_param_refs |= collect_hir_var_names(getattr(_u, 'body', []))
                for _e in getattr(_u, 'entries', []):
                    file_param_refs |= collect_hir_var_names(getattr(_e, 'body', []))
                for _c in getattr(_u, 'contains', []):
                    file_param_refs |= collect_hir_var_names(getattr(_c, 'body', []))
            src_norm = os.path.normpath(source_path)
            for pname, ptype, pinit in param_globals:
                # Skip parameters with no init value
                if not pinit:
                    continue
                is_def_file = (os.path.normpath(param_def_source.get(pname, "")) == src_norm)
                if not is_def_file and pname.lower() not in file_param_refs:
                    continue  # neither defines nor uses this PARAMETER
                # Use cpp_name from global_symbols (handles intrinsic name collisions)
                gs = getattr(ctx, 'global_symbols', {})
                gs_sym = gs.get(pname)
                resolved_name = gs_sym.cpp_name if (gs_sym and gs_sym.cpp_name) else pname
                global_vars.append(CppGlobalVar(
                    name=resolved_name,
                    type=ptype,
                    is_extern=True,     # extern in header
                    init=pinit if is_def_file else None,  # definition only in defining file
                ))

            # ENTRY shared statics (PARAMETERs emitted locally, not globally)
            global_vars.extend(file_level_static_vars)

            # COMMON block refs
            for cb in local_commons:
                common_refs.append(cb)

            # BLOCK DATA units are not callable — their DATA initialization is
            # emitted as a constructor in THIS file's .cpp (per source file).
            tu = CppTranslationUnit(
                source_path=source_path, header_name=f"{base}.h",
                includes=includes, cpp_includes=cpp_includes,
                extern_c_blocks=extern_blocks,
                global_vars=global_vars, common_blocks=common_refs,
                forward_decls=forward_decls, struct_defs=struct_defs,
                constructor_functions=file_constructors,
            )
            # ── Validate IR (2.11: errors are fatal, not warnings) ──
            v_diags = validate_translation_unit(tu)
            if v_diags:
                for d in v_diags:
                    self._dc.emit(d)
                    errors.append((source_path, f"IR validation {d.code}: {d.message}"))
            cpp_units.append(tu)

        return cpp_units, errors

    def _lower_module_body(self, hu, ctx: PassContext,
                           file_static_vars: List[CppGlobalVar]) -> List[CppFunction]:
        """Lower a MODULE unit: emit module-level globals, recurse into CONTAINS."""
        from src.hir.nodes import HirDataStmt, HirArrayConstructor, HirDeclaration as _HirD
        name = hu.name.lower() if hu.name else "unnamed"
        mod_funcs: List[CppFunction] = []
        declared: Dict[str, CppType] = {}

        module_vars = ctx.module_vars or {}
        mv_list = module_vars.get(name, [])
        module_global_names = set()
        param_global_names = {p[0].lower() for p in (ctx.param_globals or [])}

        # First pass: collect DATA initial values
        data_inits = {}
        for stmt in hu.body:
            if isinstance(stmt, HirDataStmt):
                for pair in stmt.pairs:
                    target_low = pair.target.lower()
                    target_base = target_low.split('(')[0] if '(' in target_low else target_low
                    if pair.value is not None and hasattr(pair.value, 'value'):
                        data_inits[target_base] = str(pair.value.value)

        # Second pass: emit globals with DATA inits
        for mv_info in mv_list:
            vname = mv_info["name"]
            if vname in module_global_names:
                continue
            module_global_names.add(vname)
            if vname in param_global_names:
                declared[vname] = mv_info["cpp_type"]
                continue
            cpp_type = mv_info["cpp_type"]
            init_val = mv_info.get("init_value")
            init_str = data_inits.get(vname)
            if init_str is None and init_val is not None:
                if hasattr(init_val, 'value'):
                    init_str = str(init_val.value)
                elif isinstance(init_val, str):
                    init_str = init_val
                elif isinstance(init_val, HirArrayConstructor):
                    parts = []
                    for elem in init_val.elements:
                        if hasattr(elem, 'value'):
                            parts.append(str(elem.value))
                        else:
                            parts.append('0')
                    init_str = '{' + ', '.join(parts) + '}'
            if init_str:
                cpp_init = _fortran_to_cpp_string(init_str) if isinstance(init_str, str) else init_str
                file_static_vars.append(CppGlobalVar(
                    name=vname, type=cpp_type, is_static=False, init=cpp_init))
            else:
                file_static_vars.append(CppGlobalVar(
                    name=vname, type=cpp_type, is_static=False, init="{0}"))
            declared[vname] = cpp_type

        for child_hu in hu.contains:
            child_funcs = self._lower_hir_unit_full(child_hu, ctx, [], [], [], "", "")
            for cf in child_funcs:
                # BIND(C) children keep a bare C symbol — no module prefix.
                if not cf.module_name and not cf.is_bind_c:
                    cf.module_name = name
            mod_funcs.extend(child_funcs)
        if mod_funcs:
            mod_funcs[0].comment = f"namespace {name}:"
            mod_funcs[-1].comment = f"end namespace {name}"
        return mod_funcs

    @staticmethod
    def _scan_goto_targets(stmts, targets: set):
        """Collect GOTO/ArithmeticIf/alt-return label targets from a statement list."""
        from src.hir.nodes import (HirGoto, HirArithmeticIf, HirCall, HirReturn)
        for _s in stmts:
            if isinstance(_s, HirGoto):
                if _s.target_label:
                    targets.add(_s.target_label)
                if _s.computed_labels:
                    targets.update(_s.computed_labels)
            elif isinstance(_s, HirArithmeticIf):
                targets.update([_s.neg_label, _s.zero_label, _s.pos_label])
            elif isinstance(_s, HirCall) and _s.alt_return_labels:
                targets.update(_s.alt_return_labels)
            if hasattr(_s, 'then_body') and isinstance(_s.then_body, list):
                LowerToCppIRPass._scan_goto_targets(_s.then_body, targets)
            if hasattr(_s, 'else_body') and isinstance(_s.else_body, list):
                LowerToCppIRPass._scan_goto_targets(_s.else_body, targets)
            if hasattr(_s, 'else_if_blocks') and isinstance(_s.else_if_blocks, list):
                for _eif in _s.else_if_blocks:
                    if hasattr(_eif, 'body') and isinstance(_eif.body, list):
                        LowerToCppIRPass._scan_goto_targets(_eif.body, targets)
            if hasattr(_s, 'body') and isinstance(_s.body, list):
                LowerToCppIRPass._scan_goto_targets(_s.body, targets)
            if hasattr(_s, 'cases') and isinstance(_s.cases, list):
                for _c in _s.cases:
                    if hasattr(_c, 'body') and isinstance(_c.body, list):
                        LowerToCppIRPass._scan_goto_targets(_c.body, targets)

    @staticmethod
    def _prepare_main_body(hu) -> list:
        """Trim the main body when ENTRY points exist.

        Entry-specific functions are created separately by lower_entry().
        This method excludes entry-only code from the main function body.
        When no entries exist, returns the full body unchanged.
        """
        from src.hir.nodes import (HirDeclaration, HirEntry, HirReturn)
        if not hu.entries:
            return list(hu.body)

        first_entry_idx = min(e.body_index for e in hu.entries)
        main_body = list(hu.body[:first_entry_idx])
        _has_stmts = any(not isinstance(_s, HirDeclaration) for _s in main_body)
        _ends_with_return = main_body and isinstance(main_body[-1], HirReturn)
        _extra_indices: set = set()
        _visited: set = set()

        if not _has_stmts:
            _extra_indices = set(range(first_entry_idx, len(hu.body)))
        elif not _ends_with_return:
            _extra_indices = set(range(first_entry_idx, len(hu.body)))
        else:
            _main_goto_targets: set = set()
            LowerToCppIRPass._scan_goto_targets(main_body, _main_goto_targets)
            _changed = True
            while _changed:
                _changed = False
                for _i in range(first_entry_idx, len(hu.body)):
                    _lbl = getattr(hu.body[_i], 'label', 0)
                    if _lbl in _main_goto_targets and _lbl not in _visited:
                        _visited.add(_lbl)
                        for _j in range(_i, len(hu.body)):
                            _extra_indices.add(_j)
                            LowerToCppIRPass._scan_goto_targets([hu.body[_j]], _main_goto_targets)
                            if isinstance(hu.body[_j], HirReturn):
                                break
                        _changed = True
        _extra = [hu.body[_i] for _i in sorted(_extra_indices)]
        return main_body + _extra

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
        is_mod = hu.kind == HirUnitKind.MODULE
        name = hu.name.lower() if hu.name else "unnamed"
        declared: Dict[str, CppType] = {}

        # ── MODULE ──
        # Module itself is not a callable — process its CONTAINS subprograms
        # and wrap them in a namespace.
        if is_mod:
            return self._lower_module_body(hu, ctx, file_static_vars)

        # Make global symbols available to LowerContext for lowering
        self._global_symbols = ctx.global_symbols
        # Statement function names — collected per-unit during lowering
        # (_lower_hir_assign adds each is_stmt_func assignment as it is
        # lowered).  The project-wide ctx.stmt_func_names is NOT used here:
        # a statement function is local to its defining unit, so a same-named
        # procedure in another unit must keep its CppVarDecl / implicit
        # declaration (cross-unit scope pollution).
        self._stmt_func_names: set = set()

        self._current_unit_name = hu.name.lower() if hu.name else ""
        ctx.global_symbols.set_current_unit(self._current_unit_name)
        self._current_file_id = file_id
        self._current_optional_params = {hp.name.lower() for hp in hu.params if hp.is_optional}
        self._current_unit_param_names = {hp.name.lower() for hp in hu.params}
        self._current_entry_names = {e.name.lower() for e in hu.entries}
        self._current_contained_names = {c.name.lower() for c in getattr(hu, 'contains', []) if c.name}
        raw_result_name = getattr(hu, 'result_name', '').lower() if hasattr(hu, 'result_name') else ''
        # Array result variables must NOT be remapped to _ret_<func>_ (scalar).
        # They need their own declaration as local arrays in the function body.
        # Save the original result name for array-result handling later.
        self._array_result_name = ''
        if raw_result_name:
            _rsym = ctx.global_symbols.get(raw_result_name)
            if _rsym and _rsym.is_array:
                self._array_result_name = raw_result_name
                raw_result_name = ''
        self._current_result_name = raw_result_name
        self._current_hu = hu
        self._invalidate_lctx()

        # Pre-load flow analysis for this unit (from FlowAnalysisPass)
        flow_info_all = ctx.flow_info or {}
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
            # Stash shared labels into the flow_info dict for lowering access
            self._do_flow_by_key['_shared'] = self._shared_terminal_labels

        # ── Clear per-unit DATA init mapping ──
        ctx._local_data_inits = {}

        # ── Pre-populate function params → don't re-declare them ──
        for hp in hu.params:
            declared[hp.name.lower()] = CppFundamentalType("void", 0)

        # ── Capture implicit types for this unit (used later by build_implicit_decls) ──
        gs = ctx.global_symbols
        implicit_types = ctx.implicit_types or {}
        unit_implicit = implicit_types.get((file_id, hu.name.lower()), {})

        # ── Pre-populate declared from module USE imports ──
        if not is_mod:
            module_use_map = ctx.module_use_map or {}
            import_key = (file_id, name)
            imported_names = module_use_map.get(import_key, [])
            for vname in imported_names:
                if vname not in declared:
                    gs_sym = gs.get(vname)
                    if gs_sym and not is_void_cpp_type(gs_sym.cpp_type):
                        declared[vname] = gs_sym.cpp_type

        # Detect alternate returns from params only (body scan conflates ENTRY bodies
        # where the parent unit has no alt-return params but entry points do).
        has_alt_return = (
            any(hp.is_alternate_return for hp in hu.params)
            if not is_func and not is_prog and not is_mod
            else False
        )
        self._current_has_alt_return = has_alt_return

        # ── Lower body ──
        main_body = self._prepare_main_body(hu)
        body = self._lower_hir_body(main_body, hu, ctx, declared)

        # Pre-scan for ASSIGN/assigned-GOTO → collect _f2c_assign_{var} names
        # FlowAnalysisPass collects these variables recursively (walking into
        # DO/IF bodies), so union its set with the top-level body scan below.
        f2c_assign_vars: Set[str] = set()
        unit_flow = getattr(self, '_unit_flow', None)
        if unit_flow:
            f2c_assign_vars.update(getattr(unit_flow, 'assigned_targets', {}).keys())
        for s in hu.body:
            if hasattr(s, 'is_assign_stmt') and s.is_assign_stmt:
                if hasattr(s, 'target') and hasattr(s.target, 'name'):
                    f2c_assign_vars.add(s.target.name.lower())
            if hasattr(s, 'is_assigned') and s.is_assigned:
                if hasattr(s, 'label_variable') and s.label_variable:
                    f2c_assign_vars.add(s.label_variable.lower())

        # Deduplicate CppVarDecls: array type wins over scalar, otherwise first wins.
        seen_var_decls = {}
        deduped_body = []
        for s in body:
            if isinstance(s, CppVarDecl):
                key = s.name.lower()
                if key in seen_var_decls:
                    prev_type = seen_var_decls[key]
                    # If previous was scalar and current is array-type, upgrade
                    from src.cpp_ir.cpp_types import CppArrayType as _CAT2
                    cur_is_arr = isinstance(s.type, _CAT2)
                    prev_is_arr = isinstance(prev_type, _CAT2)
                    if cur_is_arr and not prev_is_arr:
                        # Replace previous scalar decl with array decl
                        for j, ps in enumerate(deduped_body):
                            if isinstance(ps, CppVarDecl) and ps.name.lower() == key:
                                deduped_body[j] = s
                                seen_var_decls[key] = s.type
                                break
                    continue  # skip adding current (already handled above)
                seen_var_decls[key] = s.type
            deduped_body.append(s)
        body = deduped_body

        # Remove param variable declarations from body (emitter's void* deref block handles them)
        param_names = {hp.name.lower() for hp in hu.params}
        body = [s for s in body
                if not (isinstance(s, CppVarDecl) and s.name.lower() in param_names)]

        # Remove CppVarDecl for statement function names (they are emitted as lambdas)
        stmt_func_names = getattr(self, '_stmt_func_names', set())
        if stmt_func_names:
            from src.abi.mangle import safe_ident as _si_sf
            stmt_func_safe = {_si_sf(n) for n in stmt_func_names}
            body = [s for s in body
                    if not (isinstance(s, CppVarDecl)
                            and (s.name.lower() in stmt_func_names
                                 or s.name in stmt_func_safe))]

        # Add return variable if this is a function (mangled name: fun_)
        array_result_funcs = ctx.array_result_functions or set()
        is_array_ret = is_func and name in array_result_funcs
        if is_func and not is_array_ret:
            ret_var_name = emit_abi_func_name(name)
            # The return variable name collides with the function's mangled
            # C name (fun_ = fun_). Prepend '_ret' to disambiguate.
            ret_var_name = f"_ret_{name}_"
            is_assumed_char_ret = (isinstance(hu.return_type, CppStringType)
                                   and hu.return_type.length == -1)
            if is_assumed_char_ret:
                # CHARACTER*(*) return: use fstring_view from hidden buffer+length params
                # The view is inserted via early_decls below (not as a regular CppVarDecl)
                pass
            else:
                ret_type = hu.return_type if hu.return_type and not is_void_cpp_type(hu.return_type) else CppFundamentalType("void", 0)
                # Check if body already has a CppVarDecl for the return var with mangled name
                has_ret_decl = any(isinstance(s, CppVarDecl) and s.name == ret_var_name for s in body)
                if not has_ret_decl:
                    body.insert(0, CppVarDecl(name=ret_var_name, type=ret_type))
            # Also declare ENTRY return variables that are referenced in the body
            # (e.g. shared tail code reachable via GOTO from main body).
            if hu.entries:
                _body_text = ' '.join(
                    getattr(s, 'name', '') for s in body
                ) + ' '.join(
                    getattr(getattr(s, 'expr_obj', None), 'render', lambda: '')()
                    for s in body if hasattr(s, 'expr_obj')
                )
                for entry in hu.entries:
                    entry_ret_name = f"_ret_{entry.name.lower()}_"
                    if entry_ret_name not in _body_text:
                        continue
                    has_entry_ret = any(isinstance(s, CppVarDecl) and s.name == entry_ret_name for s in body)
                    if not has_entry_ret:
                        body.insert(0, CppVarDecl(name=entry_ret_name, type=ret_type))

        # Inject declarations for implicit vars that were not explicitly declared
        # Filter out vars already in declared (e.g. from module USE imports).
        # ENTRY-only params are left in implicit decls so they are declared
        # as local variables in the main body (matching Fortran semantics where
        # they are undefined when the main subroutine is entered directly).
        skip_implicit = set(declared.keys())
        filtered_implicit = {k: v for k, v in unit_implicit.items() if k not in skip_implicit}
        implicit_decls = self._build_implicit_decls(filtered_implicit, body, ctx)
        body = implicit_decls + body
        # Register implicit var names in declared so SAVE hoisting can find them.
        # filtered_implicit comes from this unit's implicit rules, so its types
        # are correct for this unit (never skewed by another unit's same-named
        # variable).
        for vname, cpp_type in filtered_implicit.items():
            if vname not in declared:
                declared[vname] = cpp_type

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
        stmt_func_names_safe = getattr(self, '_stmt_func_names', set())
        for vname, gs_sym in gs.items():
            if not gs_sym:
                continue
            if vname in skip_names:
                continue
            if getattr(gs_sym, 'is_external', False):
                continue  # EXTERNAL functions — not local variables
            if vname in stmt_func_names_safe:
                continue  # statement function — emitted as lambda
            safe_name = _safe_ident(vname)
            decl_name = gs_sym.cpp_name if gs_sym.cpp_name else safe_name
            # Skip if the variable (or its safe version) is a known procedure
            # in this unit (not referenced as a variable here).
            if (gs.is_procedure(vname) or gs.is_procedure(safe_name)):
                _cur = gs.lookup_current(vname) if gs else None
                if not (_cur is not None and _cur.used_as_variable):
                    continue
            if safe_name != vname and vname in declared:
                already_in_body = any(isinstance(s, CppVarDecl) and s.name.lower() == decl_name.lower() for s in body)
                if not already_in_body and not is_void_cpp_type(gs_sym.cpp_type):
                    body.insert(0, CppVarDecl(name=decl_name, type=gs_sym.cpp_type, init="{0}"))

        # ── ENTRY param names (excluded from file-scope hoisting) ──
        entry_param_names = set()
        if hu.entries:
            for entry in hu.entries:
                for hp in entry.params:
                    entry_param_names.add(hp.name.lower())

        # ── Hoist SAVE-d variables to file statics ──
        shared_var_names: set = set()
        # Collect init values from body declarations before removal.
        # CppVarDecl.__post_init__ converts raw str init → init_expr, then clears init.
        body_init_values: Dict[str, str] = {}
        for s in body:
            if isinstance(s, CppVarDecl):
                if s.init_expr is not None:
                    body_init_values[s.name.lower()] = s.init_expr.render()
                else:
                    body_init_values[s.name.lower()] = "{0}"
        # Collect EQUIVALENCE'd variable names — these will get aliases
        # from emit_equiv_aliases below, so they must NOT be hoisted to
        # file-scope statics here (which would create dead storage).
        equiv_var_names: set = set()
        for group in equiv_groups:
            for member in group:
                mname = member.get("name", "") if isinstance(member, dict) else ""
                if mname:
                    equiv_var_names.add(mname.lower())

        # Hoist SAVE-d variables to file scope with static storage
        # Skip module-imported vars (already emitted by module codegen) and
        # vars already in file_static_vars (e.g. from a prior module).
        existing_fsv_names = {fsv.name.lower() for fsv in file_static_vars}
        for vname, cpp_type in declared.items():
            if vname in param_names:
                continue
            if vname in entry_param_names:
                continue
            if vname in existing_fsv_names:
                continue
            # Skip EQUIVALENCE'd variables — equivalence lowering handles
            # them separately via arr_view/alias into shared buffers.
            if vname in equiv_var_names:
                continue
            # Check if this is a SAVE'd variable via global_symbols
            # (SaveParamPass records SAVE / F90-init / DATA / bare-SAVE /
            # -fno-automatic per unit on the scoped table).
            gs = ctx.global_symbols
            gs_sym = gs.get(vname)
            is_save = gs_sym and getattr(gs_sym, 'is_save', False)
            if not is_save:
                continue
            # Skip COMMON variables — they are handled by F2C_COMMON bindings
            if gs_sym and gs_sym.is_common:
                continue
            # Skip function/ENTRY names — a FUNCTION's return variable (e.g.
            # INTEGER AND with ENTRY AND) shares the function's name; hoisting
            # it to a file-scope static collides with F2C_ABI_PROC(and)()
            # (C++ forbids a variable and function with the same name).
            if vname == (hu.name.lower() if hu.name else None) \
                    or any(vname == e.name.lower() for e in hu.entries):
                continue
            # Skip assumed-size arrays — they have no compile-time known extent,
            # and the local declaration (from a DIMENSION or type declaration in
            # the current unit) provides the correct per-unit type with proper
            # extents.  Hoisting to file scope with the global symbol's
            # assumed-size type would produce an unconstructible arr<T, 0>.
            if isinstance(cpp_type, CppArrayType) and cpp_type.is_assumed_size:
                continue
            safe_vname = gs_sym.cpp_name if gs_sym.cpp_name else _safe_ident(vname)
            shared_var_names.add(safe_vname)
            existing_fsv_names.add(safe_vname)
            if cpp_type and hasattr(cpp_type, 'extents') and cpp_type.extents:
                pass
            file_static_vars.append(CppGlobalVar(
                name=safe_vname, type=cpp_type,
                is_static=True, init=body_init_values.get(safe_vname.lower(), "{0}"),
            ))
        # Also track which SAVE variables had non-empty init values
        # so we can remove redundant assignments from main body.
        # init is auto-converted to init_expr by __post_init__, so check init_expr.
        save_vars_with_init: set = set()
        local_data_inits_early = ctx._local_data_inits or {}
        from src.cpp_ir.cpp_types import CppArrayType as _CppArrType
        save_var_init_vals: Dict[str, str] = dict(local_data_inits_early)
        for s in body:
            if isinstance(s, CppVarDecl) and s.name.lower() in shared_var_names:
                has_data_init = s.name.lower() in local_data_inits_early
                # For array types with function-call DATA inits (e.g. f2c::hollerith),
                # keep the body assignment — can't use as file-scope static initializer.
                if has_data_init and isinstance(s.type, _CppArrType):
                    dinit = local_data_inits_early.get(s.name.lower(), "")
                    if '(' in dinit.lstrip():
                        continue  # skip — will remain in body
                has_nonzero_init = s.init_expr is not None and s.init_expr.render() not in ("", "{0}")
                if has_data_init or has_nonzero_init:
                    save_vars_with_init.add(s.name.lower())
                # Collect F90 declaration init values for redundant-assignment removal
                if has_nonzero_init and not has_data_init and s.init_expr is not None:
                    r = s.init_expr.render()
                    if r not in ("", "{0}") and s.name.lower() not in local_data_inits_early:
                        save_var_init_vals[s.name.lower()] = r
        # Remove shared var declarations from main body
        body = [s for s in body
                if not (isinstance(s, CppVarDecl) and s.name.lower() in shared_var_names)]
        # Remove redundant assignments for SAVE variables that have init values
        # (the init is already in the file-scope static declaration).
        # Only remove assignments whose right side is a literal matching the init value,
        # NOT regular runtime assignments like `num = num + 1`.
        from src.cpp_ir.expressions import CppLiteral, CppInitializerList
        body = [s for s in body
                if not (isinstance(s, CppExprStmt)
                        and isinstance(getattr(s, 'expr_obj', None), CppBinaryOp)
                        and isinstance(getattr(s.expr_obj, 'left', None), CppVariableRef)
                        and s.expr_obj.left.name.lower() in save_vars_with_init
                        and isinstance(getattr(s.expr_obj, 'right', None), (CppLiteral, CppInitializerList))
                        and s.expr_obj.right.render().strip()
                            == save_var_init_vals.get(s.expr_obj.left.name.lower(), None))]

        # ── EQUIVALENCE aliases ──
        if equiv_groups:
            from src.lowering.equiv_hir import emit_equiv_aliases
            emit_equiv_aliases(body, equiv_groups, declared,
                               symtab=ctx.global_symbols, int_width=ctx.int_width)
            # Hoist equivalence BUFFER to file scope when any member is
            # SAVE'd (e.g. DATA-initialized).  The buffer provides shared
            # static storage; local arr_view aliases point into it.
            # Individual SAVE'd members must NOT be hoisted separately
            # (equiv_var_names check in SAVE hoisting above prevents that).
            if equiv_var_names:
                _any_equiv_save = any(
                    ctx.global_symbols.get(vn) is not None and
                    getattr(ctx.global_symbols[vn], 'is_save', False)
                    for vn in equiv_var_names
                )
                if _any_equiv_save:
                    _new_body = []
                    # Collect primaries of EQUIVALENCE groups whose storage
                    # must persist: when ANY member of a group is SAVE'd
                    # (DATA-initialized, explicit SAVE, ...), the whole
                    # shared storage sequence is SAVE'd in Fortran.  The
                    # primary's declaration is the storage carrier (no
                    # _f2c_equiv_ buffer is created when aliases are
                    # smaller than the primary), so hoist it to file scope.
                    # COMMON members are excluded — their storage is already
                    # global via F2C_COMMON bindings.  The same exclusion
                    # extends transitively: a variable EQUIVALENCE'd to a
                    # COMMON member (directly or through a chain) shares the
                    # COMMON storage, which is inherently static — SAVE has
                    # no effect on it.  Hoisting such an alias to file scope
                    # would emit 'static auto z = arr_view(...core.data()...)'
                    # while 'core' exists only inside the function body
                    # (F2C_COMMON binding) → compile error.  Collect the
                    # transitive closure of COMMON-anchored names.
                    _common_anchored: set = set()
                    _closure_changed = True
                    while _closure_changed:
                        _closure_changed = False
                        for _group in equiv_groups:
                            if len(_group) < 2:
                                continue
                            _gp = _group[0].get("name", "").lower() if isinstance(_group[0], dict) else ""
                            if not _gp:
                                continue
                            # Any member anchored in COMMON storage anchors the
                            # WHOLE group: EQUIVALENCE makes every member share
                            # one storage sequence, so if any member is a
                            # COMMON member (or is itself aliased to one
                            # through another group), the group's storage IS
                            # the COMMON storage and the closure propagates to
                            # all members.  Checking only the primary breaks
                            # chains like IGPTH(1)->GPTH(1)->EST(6) where the
                            # middle group's primary (IGPTH) is local while its
                            # member (GPTH) is already COMMON-anchored.
                            _group_anchored = False
                            for _nm in {_gp} | {m.get("name", "").lower() for m in _group if isinstance(m, dict) and m.get("name")}:
                                _gs_m = ctx.global_symbols.get(_nm) if _nm else None
                                if _nm in _common_anchored or (_gs_m is not None and getattr(_gs_m, 'is_common', False)):
                                    _group_anchored = True
                                    break
                            if not _group_anchored:
                                continue
                            for _nm in {_gp} | {m.get("name", "").lower() for m in _group if isinstance(m, dict) and m.get("name")}:
                                if _nm not in _common_anchored:
                                    _common_anchored.add(_nm)
                                    _closure_changed = True
                    _save_primaries: set = set()
                    for _group in equiv_groups:
                        if len(_group) < 2:
                            continue
                        _gp = _group[0].get("name", "").lower() if isinstance(_group[0], dict) else ""
                        if not _gp or _gp in _save_primaries:
                            continue
                        _gs_p = ctx.global_symbols.get(_gp) if _gp else None
                        if _gp in _common_anchored:
                            continue
                        if _gs_p and getattr(_gs_p, 'is_common', False):
                            continue
                        for _gm in _group:
                            _mn = _gm.get("name", "").lower() if isinstance(_gm, dict) else ""
                            _gsm = ctx.global_symbols.get(_mn) if _mn else None
                            if _gsm and getattr(_gsm, 'is_save', False):
                                _save_primaries.add(_gp)
                                # The body declares the cpp_name (e.g. 'j1_'
                                # when J1 collides with a C library function);
                                # the hoist match below must see both spellings.
                                _gps = ctx.global_symbols.get(_gp) if _gp else None
                                if _gps and _gps.cpp_name:
                                    _save_primaries.add(_gps.cpp_name)
                                break
                    for _s in body:
                        if isinstance(_s, CppVarDecl) and _s.name.startswith('_f2c_equiv_'):
                            _init_s = ""
                            if _s.init_expr is not None:
                                _init_s = _s.init_expr.render()
                            file_static_vars.append(CppGlobalVar(
                                name=_s.name, type=_s.type,
                                is_static=True, is_extern=False, init=_init_s,
                            ))
                            continue
                        if (isinstance(_s, CppVarDecl)
                                and _s.name.lower() in _save_primaries):
                            # Drop any same-named alias (reference) declarations:
                            # the hoisted storage carrier provides the name at
                            # file scope, and the reference alias would shadow
                            # it (dedup previously removed the alias because the
                            # carrier stayed in the body).
                            # Exception: bridge primaries of EQUIVALENCE chains
                            # have no storage carrier of their own — their
                            # storage lives on the chain's root primary, so the
                            # reference alias is the ONLY binding and must be
                            # kept in the body.
                            if isinstance(_s.type, CppReferenceType):
                                _has_carrier = any(
                                    isinstance(_s2, CppVarDecl)
                                    and _s2.name.lower() == _s.name.lower()
                                    and not isinstance(_s2.type, CppReferenceType)
                                    for _s2 in body)
                                if _has_carrier:
                                    continue
                                _new_body.append(_s)
                                continue
                            _init_s = ""
                            if _s.init_expr is not None:
                                _init_s = _s.init_expr.render()
                            file_static_vars.append(CppGlobalVar(
                                name=_s.name, type=_s.type,
                                is_static=True, is_extern=False, init=_init_s,
                            ))
                            continue
                        _new_body.append(_s)
                    body = _new_body

        # ── COMMON refs (filter to only blocks this unit references) ──
        from src.hir.nodes import HirDeclaration as _HirD
        # COMMON member names THIS unit declares (for binding/skip decisions).
        # The per-unit COMMON member view (dims/types) is read from the scoped
        # symbol table inside build_common_bindings.
        unit_common_member_names = set()
        for s in hu.body:
            if isinstance(s, _HirD) and s.var_type == "COMMON":
                for v in s.variables:
                    if v.name:
                        unit_common_member_names.add(v.name.lower())
        # Block names THIS unit references — from the current unit's scope.
        ref_block_names = set()
        for n in ctx.global_symbols.current_scope_keys():
            _s = ctx.global_symbols.lookup_current(n)
            if _s is not None and _s.is_common and _s.common_name:
                ref_block_names.add(_s.common_name.lower())
        # In multi-file BLOCK DATA scenarios, "C++ side" subroutines
        # (convention: name prefix "cpp_") should not bind the last
        # BLOCK DATA-initialized COMMON member as a common_ref.
        # This matches the old generator behavior where such variables
        # remained as local (zero-initialized) instead of reading from
        # the BLOCK DATA-initialized COMMON storage.
        _exclude_vars: Set[str] = set()
        _bd_inits = ctx.blockdata_inits or []
        if _bd_inits and name.startswith('cpp_') and not is_prog and not is_mod:
            for _bd in _bd_inits:
                _cn = _bd.get("common_name", "")
                if _cn.lower() in ref_block_names:
                    _init_vars = _bd.get("vars", [])
                    if _init_vars:
                        _last = _init_vars[-1][0].lower()
                        _exclude_vars.add(_last)

        common_body, unit_commons, safe_comm_names = self._build_common_bindings(
            common_blocks, unit_common_member_names, param_names,
            gs=ctx.global_symbols,
            exclude_vars=_exclude_vars,
            default_int_width=ctx.int_width,
            unit_common_order=_collect_unit_common_order(hu.body))

        # Remove body-declared CppVarDecls that overlap with COMMON member names
        # (COMMON section already declares them)
        body = [s for s in body
                if not (isinstance(s, CppVarDecl) and s.name.lower() in (safe_comm_names - param_names))]

        # Move COMMON bindings to early_decls (emitted as a group, before the
        # void* dereference block).  Array-parameter views may reference COMMON
        # variables in their extents, so the bindings must precede the derefs.
        early_decls = common_body
        _remaining = []
        for _s in body:
            _ctype = getattr(_s, 'type', None)
            if (isinstance(_s, CppVarDecl) and isinstance(_ctype, CppArrayType) and
                    any(_ext in safe_comm_names for _ext in _ctype.extents)):
                # Defer array decls whose extents reference COMMON variables
                # so they appear after early_decls (which includes COMMON bindings).
                early_decls.append(_s)
            else:
                _remaining.append(_s)
        body = _remaining

        # Deduplicate CppVarDecls (may come from both implicit_decls and lowered body)
        # SAVE-hoisted variables live at file scope (shared_var_names) — seed the
        # dedup set with them so nested duplicate declarations (e.g. a DO loop
        # variable declared inside an enclosing loop body) are also removed.
        # Fortran has no block scoping: every reference must bind to the single
        # function/file-scoped variable, never a shadowing block-local.
        from src.cpp_ir.transform import dedup_cpp_var_decls, apply_data_inits, insert_assign_tracking_var
        body = dedup_cpp_var_decls(body, {n.lower() for n in shared_var_names})

        # ── ASSIGN tracking variable declarations ──
        # ifort -i8 stores the label code directly in the variable (no tracking var).
        use_label_codes = ctx.fortran_compiler == "ifort" and ctx.int_width == 8
        if f2c_assign_vars and not use_label_codes:
            for var_name in sorted(f2c_assign_vars):
                body = insert_assign_tracking_var(body, var_name)

        local_data_inits = ctx._local_data_inits or {}
        if local_data_inits:
            def _is_commontype(t):
                return isinstance(t, CppTemplateType) and t.kind == KIND_COMMON_REF
            body = apply_data_inits(body, local_data_inits, _is_commontype)

        # Apply DATA initializers to SAVE static variables (hoisted to file_static_vars)
        # For array types with non-trivial inits (function calls like f2c::hollerith),
        # don't set file-scope init — let the body assignment handle it.
        if local_data_inits and file_static_vars:
            from src.cpp_ir.cpp_types import CppArrayType as _CppArrType
            for fsv in file_static_vars:
                dinit = local_data_inits.get(fsv.name.lower())
                if dinit is not None:
                    if isinstance(fsv.type, _CppArrType) and '(' in dinit.lstrip():
                        continue
                    fsv.init = dinit

        # ── Array-valued function: replace result variable with hidden-param view ──
        if is_array_ret and self._array_result_name:
            _res_name = self._array_result_name
            from src.cpp_ir.cpp_types import CppArrayType as _ArrT
            from src.cpp_ir.expressions import CppFunctionCall, CppReinterpretCast
            from src.abi.types import type_to_string as _emit_type
            _new_body = []
            for _s in body:
                if isinstance(_s, CppVarDecl) and _s.name.lower() == _res_name:
                    if isinstance(_s.type, _ArrT):
                        _safe_res_name = _s.name
                        _elem_type = _emit_type(_s.type.element_type)
                        _rank = len(_s.type.extents)
                        _extents = _s.type.extents
                        _dim_str = ', '.join(str(e) for e in _extents)
                        _res_view_init = (
                            f"{arr_type_name(_elem_type, _rank)}(static_cast<{_elem_type}*>(_p_result), "
                            f"std::array<int, {_rank}>{{{_dim_str}}})"
                        )
                        _new_body.append(CppVarDecl(
                            name=_safe_res_name, type=_s.type,
                            init_expr=CppLiteral(value=_res_view_init)))
                    else:
                        _new_body.append(_s)
                else:
                    _new_body.append(_s)
            body = _new_body

        # ── Parameters (hp.cpp_type + is_assumed_char pre-resolved by prior passes) ──
        # Skip unnamed (alternate return) params when using return-value mechanism
        params = []
        for i, hp in enumerate(hu.params):
            if has_alt_return and (not hp.name or hp.is_alternate_return):
                continue  # alt returns use return value, not void* params
            cpp_type = hp.cpp_type or CppFundamentalType("void", 0)
            is_ac = hp.is_assumed_char
            from src.abi.mangle import safe_ident as _si
            _pname = _si(hp.name.lower())
            # Symbol table keys are the Fortran names (lowercased), not the
            # safe_ident form.  Look up with the Fortran name so renames
            # (e.g. shadowed-variable "case" → "case_var") are honored.
            _sym = ctx.global_symbols.get(hp.name.lower())
            _cpp_name = _sym.cpp_name if (_sym and _sym.cpp_name) else _pname
            # INTENT(IN): declare the typed alias const (audit #7 consumer).
            _is_const = bool(_sym) and str(getattr(_sym, 'intent', '')).upper() == "IN"
            # BIND(C) VALUE: parameter is passed by value, not via void*.
            _is_value = bool(hu.is_bind_c) and bool(hp.is_value)
            _is_byaddr = bool(hu.is_bind_c) and not bool(hp.is_value)
            params.append(CppParam(name=_pname, cpp_name=_cpp_name, type=cpp_type,
                                   is_void_ptr=not _is_value,
                                   is_assumed_char=is_ac,
                                   is_optional=hp.is_optional,
                                   is_const=_is_const,
                                   is_value=_is_value,
                                   is_bind_c_byaddr=_is_byaddr))
            if is_ac:
                params.append(CppParam(
                    name=f"_f2c_len_{hp.name.lower()}",
                    type=CppFundamentalType("f2c_len", 4),
                    is_void_ptr=False, is_assumed_char=False))
            # Assumed-shape: add hidden dimension parameters
            if isinstance(cpp_type, CppArrayType) and cpp_type.is_assumed_shape:
                for di in range(len(cpp_type.extents)):
                    params.append(CppParam(
                        name=f"_f2c_dim_{hp.name.lower()}_{di}",
                        type=CppFundamentalType("int", 4),
                        is_void_ptr=False, is_assumed_char=False))

        # ── CHARACTER*(*) return: add hidden result buffer + length params ──
        is_assumed_char_ret = (is_func and isinstance(hu.return_type, CppStringType)
                               and hu.return_type.length == -1)
        if is_assumed_char_ret:
            # Assumed-char return buffer param (like a CHARACTER*(*) param):
            # expand_void_params will create `fstring_view _ret_{name}_(char*, len)`.
            params.append(CppParam(
                name=f"_ret_{name}_",
                type=CppFundamentalType("void", 0),
                is_void_ptr=True, is_assumed_char=True))
            # Hidden length param: expand_void_params expects `_f2c_len__ret_{name}_`
            params.append(CppParam(
                name=f"_f2c_len__ret_{name}_",
                type=CppFundamentalType("f2c_len", 4),
                is_void_ptr=False, is_assumed_char=False))

        # ── Array-valued function result: add hidden result pointer param ──
        if is_array_ret:
            params.append(CppParam(
                name=f"result",
                type=CppFundamentalType("void", 0),
                is_void_ptr=True, is_assumed_char=False))

        # Reorder params: move _f2c_len_ (hidden CHARACTER length) to end
        # to match native Fortran ABI (hidden lengths after all visible args).
        params = ([p for p in params if not p.name.startswith("_f2c_len_")]
                  + [p for p in params if p.name.startswith("_f2c_len_")])

        self._finalize_params(params, name, ctx)

        ret_type = hu.return_type if is_func and hu.return_type and not is_void_cpp_type(hu.return_type) else CppFundamentalType("void", 0)
        if has_alt_return:
            ret_type = CppFundamentalType("f2c_integer", ctx.int_width)
        if is_assumed_char_ret or is_array_ret:
            ret_type = CppFundamentalType("void", 0)

        if is_prog:
            func_name = "main"
        elif hu.is_bind_c:
            # BIND(C): bare C symbol — no underscore, no module prefix.
            func_name = name.lower()
        else:
            func_name = emit_abi_func_name(name)
        if is_prog:
            ret_type = CppFundamentalType("int", 4)

        # ── CONTAINS subprograms → lambdas (must be before CppFunction creation) ──
        if hu.contains:
            contains_lambdas: List[CppStatement] = []
            # Save parent context (naming + ret_type + contained)
            saved_unit_name = self._current_unit_name
            saved_optional_params = self._current_optional_params
            saved_entry_names = self._current_entry_names
            saved_contained_names = self._current_contained_names
            saved_result_name = self._current_result_name
            saved_unit_param_names = self._current_unit_param_names
            saved_ret_type = ret_type
            for child_hu in hu.contains:
                c_name = child_hu.name.lower()
                is_child_func = child_hu.kind.name == 'FUNCTION'
                child_ret = child_hu.return_type if is_child_func else None

                # Set naming context to child for return variable mapping
                self._current_unit_name = c_name
                ctx.global_symbols.set_current_unit(c_name)
                self._current_optional_params = {hp.name.lower() for hp in child_hu.params if hp.is_optional}
                self._current_unit_param_names = {hp.name.lower() for hp in child_hu.params}
                self._current_entry_names = set()
                _c_result_name = getattr(child_hu, 'result_name', '').lower() if hasattr(child_hu, 'result_name') else ''
                if _c_result_name:
                    _c_rsym = ctx.global_symbols.get(_c_result_name)
                    if _c_rsym and _c_rsym.is_array:
                        _c_result_name = ''
                self._current_result_name = _c_result_name
                # Child has no own contained functions (nested contains not supported)
                self._current_contained_names = set()
                self._invalidate_lctx()  # context switched to child

                # Pre-populate declared with child params (so they're known as params)
                child_declared: Dict[str, CppType] = {}
                for hp in child_hu.params:
                    child_declared[hp.name.lower()] = CppFundamentalType("void", 0)

                # Lower child body
                child_body = self._lower_hir_body(child_hu.body, child_hu, ctx,
                                                  child_declared)
                if not child_body:
                    child_body = []

                # Add return variable declaration for functions
                if is_child_func and child_ret and not is_void_cpp_type(child_ret):
                    ret_var = f"_ret_{c_name}_"
                    child_body.insert(0, CppVarDecl(
                        name=ret_var, type=child_ret, init="{0}"))

                # Build child params (void* ABI)
                from src.abi.mangle import safe_ident as _si
                child_params = []
                for hp in child_hu.params:
                    ptype = hp.cpp_type or CppFundamentalType("void", 0)
                    _cpname = _si(hp.name.lower())
                    # Symbol table keys are the Fortran names (lowercased).
                    _csym = ctx.global_symbols.get(hp.name.lower())
                    _ccpp_name = _csym.cpp_name if (_csym and _csym.cpp_name) else _cpname
                    child_params.append(CppParam(
                        name=_cpname, cpp_name=_ccpp_name, type=ptype, is_void_ptr=True,
                        is_optional=hp.is_optional))
                self._finalize_params(child_params, c_name, ctx)

                # Lambda return
                if is_child_func:
                    ret_type = child_ret or CppFundamentalType("void", 0)
                    ret_var = f"_ret_{c_name}_"
                    child_body.append(CppReturn(value=ret_var))
                else:
                    ret_type = CppFundamentalType("void", 0)
                    child_body.append(CppReturn(value=""))

                contains_lambdas.append(CppLambda(
                    name=c_name,
                    params=child_params,
                    body=child_body,
                    return_type=ret_type if not is_void_cpp_type(ret_type) else None,
                ))
            # Restore parent naming context
            self._current_unit_name = saved_unit_name
            ctx.global_symbols.set_current_unit(saved_unit_name)
            self._current_optional_params = saved_optional_params
            self._current_entry_names = saved_entry_names
            self._current_contained_names = saved_contained_names
            self._current_result_name = saved_result_name
            self._current_unit_param_names = saved_unit_param_names
            self._invalidate_lctx()  # context restored to parent
            ret_type = saved_ret_type
            # Insert lambda declarations after all variable declarations,
            # so captured host variables (like `cc`) are in scope.
            insert_pos = 0
            for i, s in enumerate(body):
                if isinstance(s, CppVarDecl):
                    insert_pos = i + 1
                else:
                    break
            body = body[:insert_pos] + contains_lambdas + body[insert_pos:]

        # Add trailing return for functions (auto-generated by emitter
        # would use func.name which collides with the return variable name
        # when function name == return variable name).
        # Only add if body doesn't already end with a return (avoid duplicates).
        is_assumed_char_ret = (is_func and isinstance(hu.return_type, CppStringType)
                               and hu.return_type.length == -1)
        if is_func and not is_assumed_char_ret and not is_array_ret and not (body and isinstance(body[-1], CppReturn)):
            body.append(CppReturn(value=f"_ret_{name}_"))
        elif has_alt_return and not (body and isinstance(body[-1], CppReturn)):
            body.append(CppReturn(value="0"))

        functions = [CppFunction(
            name=func_name,
            return_type=ret_type,
            params=params,
            early_decls=early_decls,
            body=body,
            is_program=is_prog,
            is_bind_c=bool(hu.is_bind_c),
        )]

        # ── ENTRY points ──
        if hu.entries:
            from src.lowering.entry_hir import lower_entry
            for entry in hu.entries:
                entry_func = lower_entry(self, hu, entry, ctx, declared,
                                         common_blocks, equiv_groups,
                                         file_static_vars, file_id)
                if entry_func:
                    functions.append(entry_func)

        return functions

    def _lower_hir_body(self, body_stmts: list, hu, ctx: PassContext,
                        declared: Dict[str, CppType]) -> List[CppStatement]:
        """Lower a list of HirStmt to CppStatement list."""
        from src.hir.nodes import HirDataStmt

        result: List[CppStatement] = []
        data_stmts: List[CppStatement] = []

        for stmt in body_stmts:
            is_data = isinstance(stmt, HirDataStmt)
            r = self._lower_hir_stmt(stmt, hu, ctx, declared)
            if r:
                items = r if isinstance(r, list) else [r]
                if is_data:
                    data_stmts.extend(items)
                else:
                    result.extend(items)

        # Insert DATA initializations after the LAST prologue declaration
        # (before any executable statement).  Only declarations in the
        # prologue block are considered — DO-loop variables declared later
        # must not pull DATA stmts past executable code.
        if data_stmts:
            insert_pos = 0
            for i, s in enumerate(result):
                if isinstance(s, CppVarDecl):
                    insert_pos = i + 1
                elif isinstance(s, CppExprStmt) and isinstance(getattr(s, 'expr_obj', None), CppF2CCommonBind):
                    insert_pos = i + 1
                else:
                    break
            result[insert_pos:insert_pos] = data_stmts

        return result

    def _lower_hir_stmt(self, stmt, hu, ctx: PassContext,
                        declared: Dict[str, CppType]) -> Optional[Any]:
        """Lower a single HirStmt — delegates to stmt_hir.lower_stmt."""
        from src.hir.nodes import (HirContinue, HirFormat, HirDataStmt, HirUnitKind)

        # ── Label handling (shared DO terminal dedup) ──
        if stmt.label:
            shared_labels = getattr(self, '_shared_terminal_labels', set())
            is_continue = isinstance(stmt, HirContinue)
            if stmt.label in shared_labels and not is_continue:
                inner = self._lower_hir_stmt(stmt, hu, ctx, declared)
                return inner
            if isinstance(stmt, HirFormat):
                return None
            lbl_stmt = CppLabel(label=stmt.label)
            # Clear label before recursion to prevent infinite loop
            saved_label = stmt.label
            stmt.label = 0
            inner = self._lower_hir_stmt(stmt, hu, ctx, declared)
            stmt.label = saved_label
            if inner:
                return [lbl_stmt] + (inner if isinstance(inner, list) else [inner])
            return [lbl_stmt]

        # ── DATA → COMMON collection (Pass concern) ──
        if isinstance(stmt, HirDataStmt):
            gs = ctx.global_symbols
            # Classify each pair of the DATA statement.  A statement is
            # "mixed" when it initializes both a COMMON variable and at least
            # one local (non-COMMON) variable; gfortran's effective COMMON
            # value differs for such statements (see CommonDataInitPass).
            pair_info = []
            for pair in stmt.pairs:
                target_low = pair.target.lower()
                target_base = target_low.split('(')[0] if '(' in target_low else target_low
                tsym = gs.get(target_base)
                is_common = tsym is not None and getattr(tsym, 'is_common', False)
                pair_info.append((pair, target_base, tsym, is_common))
            stmt_mixed = any(not is_common for _, _, _, is_common in pair_info)
            for pair, target_base, tsym, is_common in pair_info:
                if is_common and hu.kind not in (HirUnitKind.PROGRAM, HirUnitKind.BLOCK_DATA):
                    self._collect_common_data(ctx, pair, target_base, mixed=stmt_mixed)
                elif (not is_common and hu.kind not in
                      (HirUnitKind.BLOCK_DATA, HirUnitKind.MODULE)
                      and pair.target == target_base and pair.value
                      and not pair.array_values
                      and pair.target_substr_lo is None
                      and pair.target_substr_hi is None):
                    lctx = self._build_lower_ctx()
                    val_cpp = lower_expr(pair.value, lctx)
                    if val_cpp is not None:
                        data_key = tsym.cpp_name if tsym and tsym.cpp_name else target_base
                        ctx._local_data_inits[data_key] = val_cpp.render()

        # ── Delegate to stmt_hir ──
        flow_info = getattr(self, '_unit_flow', {}) or {}
        do_flow_by_key = getattr(self, '_do_flow_by_key', {}) or {}
        return _lower_stmt(stmt, hu, self._build_lower_ctx(), declared,
                          call_lowerer=_lower_call, flow_info=do_flow_by_key)

    # ── HirStmt → CppIR helpers ──────────────────────────────────────

    def _lower_hir_decl(self, stmt, ctx, declared: Dict[str, CppType]):
        """Lower HirDeclaration — delegates to stmt_hir."""
        from src.lowering.stmt_hir import _lower_hir_decl as _impl
        return _impl(stmt, self._build_lower_ctx(), declared)

    def _lower_hir_slice_assign(self, stmt, ctx):
        """Lower array slice assignment — delegates to stmt_hir."""
        from src.lowering.stmt_hir import _lower_hir_slice_assign as _impl
        return _impl(stmt, self._build_lower_ctx())

    def _lower_hir_assign(self, stmt, ctx):
        """Lower HirAssignment to CppExprStmt — delegates to stmt_hir."""
        from src.hir.nodes import HirVariable

        is_stmt_func = getattr(stmt, 'is_stmt_func', False)
        if is_stmt_func:
            name = stmt.target.name.lower()
            self._stmt_func_names.add(name)
            self._lctx_cache_dirty = True  # ctx.stmt_func_names must refresh

        # Pre-process: function return value renaming for direct assignments
        # The HIR-level lowering handles the rest
        from src.lowering.stmt_hir import _lower_hir_assign as _impl
        return _impl(stmt, self._build_lower_ctx())


    @staticmethod
    def _is_simple_var(expr) -> bool:
        """Check if a HIR expression is a simple variable reference."""
        from src.hir.nodes import HirVariable
        return isinstance(expr, HirVariable)

    def _collect_common_data(self, ctx: PassContext, pair, target_base: str,
                             mixed: bool = False):
        """Collect COMMON DATA init for emission in main().

        Stores ALL values per COMMON variable in order (1st DATA = idx 0),
        each tagged with whether its DATA statement also initialized local
        (non-COMMON) variables ("mixed").  CommonDataInitPass selects the
        compiler-appropriate entry:
          gfortran → idx 0 when all entries are pure (COMMON-only, block-data
                     style); otherwise idx -1 (last DATA wins)
          ifort    → idx -1 (last DATA wins, default)
        """
        from collections import defaultdict
        common_data = ctx._common_data_init
        if common_data is None:
            ctx._common_data_init = defaultdict(list)
            common_data = ctx._common_data_init
        # Handle both scalar and array DATA (array_values for aggregate init)
        array_vals = getattr(pair, 'array_values', None) or []
        if array_vals:
            val_strs = []
            for v in array_vals:
                vs = expr_to_str(v, self._build_lower_ctx())
                if vs:
                    val_strs.append(vs)
            if val_strs:
                common_data[target_base].append(("{" + ", ".join(val_strs) + "}", mixed))
        else:
            val_str = expr_to_str(pair.value, self._build_lower_ctx())
            if val_str:
                common_data[target_base].append((val_str, mixed))


    def _build_implicit_decls(self, unit_implicit, body, ctx):
        """Build CppVarDecls for implicit variables — delegates to decl_hir."""
        return _build_implicit_decls(unit_implicit, body, self._build_lower_ctx())

    @staticmethod
    def _build_common_bindings(common_blocks, declared_names, param_names,
                               gs=None,
                               exclude_vars=None,
                               default_int_width=4,
                               unit_common_order=None):
        """Emit COMMON block member declarations — delegates to common_hir."""
        return _build_common_bindings(common_blocks, declared_names, param_names,
                                      gs=gs, exclude_vars=exclude_vars,
                                      default_int_width=default_int_width,
                                      unit_common_order=unit_common_order)

    def _lower_hir_if(self, stmt, hu, ctx, declared):
        """Lower HirIf — delegates to stmt_hir."""
        from src.lowering.stmt_hir import _lower_hir_if as _impl
        flow_info = getattr(self, '_do_flow_by_key', {}) or {}
        return _impl(stmt, hu, self._build_lower_ctx(), declared,
                    call_lowerer=_lower_call, flow_info=flow_info)

    def _lower_hir_do(self, stmt, hu, ctx, declared):
        """Lower HirDoLoop — delegates to stmt_hir."""
        from src.lowering.stmt_hir import _lower_hir_do as _impl
        flow_info = getattr(self, '_do_flow_by_key', {}) or {}
        return _impl(stmt, hu, self._build_lower_ctx(), declared,
                    call_lowerer=_lower_call, flow_info=flow_info)

    def _lower_hir_io(self, stmt, ctx):
        """Lower HirIoStmt — delegates to io_hir."""
        lower_ctx = self._build_lower_ctx()
        return _lower_io(stmt, lower_ctx,
                        format_labels=lower_ctx.format_labels,
                        hir_units=ctx.hir_units)

    def _lower_hir_select_case(self, stmt, hu, ctx, declared):
        """Lower HirSelectCase — delegates to stmt_hir."""
        from src.lowering.stmt_hir import _lower_hir_select_case as _impl
        flow_info = getattr(self, '_do_flow_by_key', {}) or {}
        return _impl(stmt, hu, self._build_lower_ctx(), declared,
                    call_lowerer=_lower_call, flow_info=flow_info)

    # ── Utility ──────────────────────────────────────────────────────

    @staticmethod
    def _finalize_params(params: list, name: str, ctx: PassContext) -> list:
        """Apply char_len defaults and pad params to match max call args.

        Shared by ``_lower_hir_unit_full`` and ``src.lowering.entry_hir.lower_entry``
        (architecture audit N-2).
        """
        # Set default values for trailing char len params
        for pi in range(len(params) - 1, -1, -1):
            if params[pi].name.startswith("_f2c_len_"):
                params[pi].default_value = "-1"
            else:
                break

        # Pad to match max call args
        call_counts = ctx.call_arg_counts or {}
        max_args = call_counts.get(name, -1)
        if max_args > len(params):
            for pi in range(len(params), max_args):
                params.append(CppParam(
                    name=f"_extra_{pi}",
                    type=CppFundamentalType("void", 0),
                    is_void_ptr=True))
        return params

    @staticmethod
    def _call_args_exprs(args):
        """Extract HirExpr list from HirCallArg list."""
        return [(a.expr if hasattr(a, 'expr') else a) for a in args]
