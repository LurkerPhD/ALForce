"""
Forward declaration resolution pass.

Pre-computes forward declarations for EXTERNAL functions and cross-file
call targets BEFORE lowering, so LowerToCppIRPass doesn't need to query
global_symbols, implicit_types, or assumed_char_params for signature generation.

Writes ctx._external_fwd_decls: Dict[str, List[str]]
  Key: normalized source_path
  Value: list of "ret_type F2C_ABI_PROC(name)(void*, ...);" strings
"""

from __future__ import annotations
import os
from typing import Dict, List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult, is_void_cpp_type
from src.cpp_ir.emitter import emit_abi_fwd_decl
from src.hir.nodes import HirUnitKind
from src.passes.hir_utils import collect_func_calls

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
                          "interface_map", "stmt_func_names", "struct_defs",
                          "unit_implicit_rules", "module_rename_map",
                          "func_def_file"}
    produces: Set[str] = {"_external_fwd_decls"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        from src.ast_nodes import INTRINSIC_NAMES
        gs = ctx.global_symbols
        h_units = ctx.hir_units or []
        impl_types = ctx.implicit_types or {}
        stmt_func_names = ctx.stmt_func_names or set()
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
            self._count_call_args(hu, call_arg_counts, gs)
            self._collect_alt_return_targets(hu, alt_return_targets)

        # ── Build all unit names (for exclusion) ──
        all_units_lower = {hu.name.lower() for hu in h_units if hu.name}
        # Separate set of locally-defined unit names (before adding EXTERNAL below)
        h_unit_names = set(all_units_lower)
        # Also add contained function names (they are lambdas, not external ABI functions)
        for hu in h_units:
            for child in getattr(hu, 'contains', []):
                if child.name:
                    cname = child.name.lower()
                    all_units_lower.add(cname)
                    h_unit_names.add(cname)
        for hu in h_units:
            for entry in getattr(hu, 'entries', []):
                all_units_lower.add(entry.name.lower())
                h_unit_names.add(entry.name.lower())
        # Also add EXTERNAL-declared functions
        all_param_names: Set[str] = set()
        for hu in h_units:
            for hp in hu.params:
                all_param_names.add(hp.name.lower())
        for name, sym in gs.items():
            if getattr(sym, 'is_external', False) and name not in all_param_names:
                all_units_lower.add(name)

        # ── Collect call targets per source file ──
        # Only functions a file actually calls may get a fallback decl;
        # functions defined elsewhere are handled via cross-file #include.
        interface_map: Dict[str, list] = ctx.interface_map or {}
        func_def_file: Dict[str, str] = ctx.func_def_file or {}
        file_call_targets: Dict[str, Set[str]] = {}
        for hu in h_units:
            sf = hu.source_file or "_unknown_"
            tset = file_call_targets.setdefault(sf, set())
            for s in hu.body:
                nm = type(s).__name__
                if nm == 'HirCall' and hasattr(s, 'name'):
                    tset.add(s.name.lower())
                collect_func_calls(s, tset)
        # Remove interface names — they are not real callable functions
        # Remove USE-rename aliases (e.g. "process => long_subroutine_name" —
        # 'process' is a local alias, not an external function name).
        # The rename resolution in lowering will translate it to the original name.
        rename_map = ctx.module_rename_map or {}
        all_alias_names = set()
        for unit_renames in rename_map.values():
            all_alias_names.update(unit_renames.keys())
        intrin_lower = {n.lower() for n in INTRINSIC_NAMES}
        for sf in list(file_call_targets):
            file_call_targets[sf] -= set(interface_map.keys())
            file_call_targets[sf] -= intrin_lower
            file_call_targets[sf] -= all_alias_names

        # ── file_id is available directly on each HirUnit ──
        file_id_map = {hu.source_file: hu.file_id for hu in h_units if hu.source_file}

        # ── Pre-compute per-file IMPLICIT rules ──
        unit_rules = ctx.unit_implicit_rules or {}
        rules_by_file_id: Dict[str, Dict[str, str]] = {}
        for (_fid, _uname), rules in unit_rules.items():
            rules_by_file_id.setdefault(_fid, {}).update(rules)

        # ── Indexed lookups (replace O(h_units)/O(impl_types) linear scans) ──
        from src.cpp_ir.cpp_types import CppStringType
        unit_by_name: Dict[str, object] = {}
        for hu in h_units:
            if hu.name and hu.name.lower() not in unit_by_name:
                unit_by_name[hu.name.lower()] = hu
        entry_by_name: Set[str] = set()
        for hu in h_units:
            for entry in getattr(hu, 'entries', []):
                if entry.name:
                    entry_by_name.add(entry.name.lower())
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
                    hidden = sum(1 for hp in hu.params if hp.name and hp.is_assumed_char)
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
                        hidden = sum(1 for hp in entry.params if hp.name and hp.is_assumed_char)
                        param_count_by_name[n] = len(real_params) + hidden

        # ── Precompute EXTERNAL names (don't rescan all gs per source) ──
        external_names = [name for name, sym in gs.items()
                          if getattr(sym, 'is_external', False)]

        # ── Memoized ret-type resolver ──
        # `file_rules` only affects the final IMPLICIT fallback via the name's
        # first letter, so the memo key is (name, first-letter rule).
        ret_memo: Dict[tuple, str] = {}

        def _resolve_ret(name, sym, file_rules):
            first_rule = file_rules.get(name[0].lower()) if name and file_rules else None
            key = (name, first_rule)
            if key not in ret_memo:
                ret_memo[key] = self._resolve_ret_type(
                    name, sym, impl_type_by_name, unit_by_name, entry_by_name,
                    file_rules, alt_return_targets, array_result_funcs)
            return ret_memo[key]

        # ── Build decls per source file ──
        result: Dict[str, List[str]] = {}
        # Group h_units by source_path
        sources = sorted({hu.source_file or "_unknown_" for hu in h_units})
        for source_path in sources:
            curr_norm = os.path.normpath(source_path)
            file_id = file_id_map.get(source_path, "")
            file_rules: Dict[str, str] = rules_by_file_id.get(file_id, {})
            decls: List[str] = []
            seen: Set[str] = set()
            local_targets = file_call_targets.get(source_path, set())

            # (A) EXTERNAL-declared functions THIS FILE calls and that are
            # not defined anywhere in the conversion → fallback decl.
            for name in external_names:
                if name not in local_targets:
                    continue
                if name in func_def_file:
                    continue  # defined elsewhere → cross-file include handles it
                if name in all_param_names:
                    continue
                if name.upper() in INTRINSIC_NAMES:
                    continue
                if name in h_unit_names:
                    continue
                ret = _resolve_ret(name, gs[name], file_rules)
                n_args = call_arg_counts.get(name, 1)
                sig = emit_abi_fwd_decl(ret, name, n_args)
                if sig not in seen:
                    decls.append(sig)
                    seen.add(sig)

            # (B) Call targets THIS FILE calls that are undefined anywhere
            # in the conversion → fallback decl at the call site.
            for cname in sorted(local_targets):
                if cname in func_def_file:
                    continue  # defined elsewhere → cross-file include handles it
                if cname in all_units_lower:
                    continue  # contained function (lambda, not ABI-exported)
                if cname in all_param_names:
                    continue  # dummy argument (function pointer)
                if cname in stmt_func_names:
                    continue  # statement function (lambda)
                if cname in struct_names:
                    continue
                if any(cname in s for s in seen):
                    continue
                ret = _resolve_ret(cname, gs.get(cname), file_rules)
                n_args = param_count_by_name.get(cname, call_arg_counts.get(cname, 1))
                sig = emit_abi_fwd_decl(ret, cname, n_args)
                decls.append(sig)
                seen.add(sig)

            result[curr_norm] = decls

        ctx._external_fwd_decls = result
        return PassResult.success(input_data)

    @staticmethod
    def _resolve_ret_type(name: str, sym, impl_type_by_name: dict,
                          unit_by_name: dict, entry_by_name: set,
                          file_rules: dict = None,
                          alt_return_targets: Set[str] = None,
                          array_result_funcs: Set[str] = None) -> str:
        """Determine the C++ return type for a function name.

        All lookups are O(1) dict/set probes against prebuilt indexes
        (no linear scans of the full HIR / implicit-types maps).
        """
        from src.cpp_ir.cpp_types import CppStringType

        # 0) Array-valued function → hidden-parameter ABI → void
        if array_result_funcs and name in array_result_funcs:
            return "void"

        # 1) From HirSymbol.cpp_type
        if sym and not is_void_cpp_type(sym.cpp_type):
            # CppStringType: CHARACTER function → hidden-parameter ABI → void
            if isinstance(sym.cpp_type, CppStringType):
                return "void"
            if hasattr(sym.cpp_type, 'name'):
                return sym.cpp_type.name

        # 2) SUBROUTINE (with or without alternate returns)
        hu = unit_by_name.get(name)
        if hu is not None and hu.kind == HirUnitKind.SUBROUTINE:
            if any(hp.is_alternate_return for hp in hu.params):
                return "f2c_integer"
            return "void"  # Regular subroutine → void

        # 3) SUBROUTINE ENTRY → void
        if name in entry_by_name:
            return "void"

        # 3b) Cross-file call target with alternate returns (detected from call sites)
        if alt_return_targets and name in alt_return_targets:
            return "f2c_integer"

        # 4) From implicit_types
        ct = impl_type_by_name.get(name)
        if ct is not None and hasattr(ct, 'name') and ct.name:
            return ct.name

        # 5) From calling unit's IMPLICIT rules (stored by ImplicitResolverPass)
        if file_rules and name:
            first = name[0].lower()
            fort_type = file_rules.get(first)
            if fort_type == "INTEGER":
                return "f2c_integer"
            if fort_type == "REAL":
                return "f2c_real"
            if fort_type in ("DOUBLE PRECISION", "DOUBLE"):
                return "f2c_double"
            if fort_type == "LOGICAL":
                return "f2c_logical"

        # 6) Implicit typing: I-N → integer, others → real
        return "f2c_integer" if name and name[0] in 'ijklmn' else "f2c_real"

    @staticmethod
    def _collect_alt_return_targets(hu, result: Set[str]):
        """Collect names of call targets that have alternate return labels."""
        from src.hir.nodes import HirCall, HirFunctionCall
        def _scan(n):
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
            if hasattr(n, 'target'): _scan(n.target)
            if hasattr(n, 'value'): _scan(n.value)
            if hasattr(n, 'start'): _scan(n.start)
            if hasattr(n, 'end'): _scan(n.end)
        for s in hu.body:
            _scan(s)

    @staticmethod
    def _count_call_args(hu, result: dict, gs: dict = None):
        """Count max call args per function name, including hidden CHARACTER lengths."""
        from src.hir.nodes import HirCall, HirFunctionCall
        from src.cpp_ir.cpp_types import CppStringType
        def _scan(n):
            if isinstance(n, (HirCall, HirFunctionCall)):
                nm = n.name.lower()
                cnt = len(n.args)
                # Each CHARACTER argument adds a hidden length parameter
                if gs:
                    for a in n.args:
                        ea = a.expr if hasattr(a, 'expr') else a
                        if hasattr(ea, 'name'):
                            a_sym = gs.get(ea.name.lower())
                            if a_sym and isinstance(a_sym.cpp_type, CppStringType):
                                cnt += 1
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
            if hasattr(n, 'target'): _scan(n.target)
            if hasattr(n, 'value'): _scan(n.value)
            if hasattr(n, 'start'): _scan(n.start)
            if hasattr(n, 'end'): _scan(n.end)
        for s in hu.body:
            _scan(s)
