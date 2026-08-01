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
                          "unit_implicit_rules", "module_rename_map"}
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

        # ── Build source file maps ──
        hs_sources: Dict[str, str] = {}
        for hu in h_units:
            if hu.name:
                hs_sources[hu.name.lower()] = hu.source_file or ""
            for entry in getattr(hu, 'entries', []):
                hs_sources[entry.name.lower()] = hu.source_file or ""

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

        # ── Collect all call targets ──
        interface_map: Dict[str, list] = ctx.interface_map or {}
        call_targets: Set[str] = set()
        for hu in h_units:
            for s in hu.body:
                nm = type(s).__name__
                if nm == 'HirCall' and hasattr(s, 'name'):
                    call_targets.add(s.name.lower())
                collect_func_calls(s, call_targets)
        # Remove interface names — they are not real callable functions
        call_targets -= set(interface_map.keys())
        call_targets -= {n.lower() for n in INTRINSIC_NAMES}
        # Remove USE-rename aliases (e.g. "process => long_subroutine_name" —
        # 'process' is a local alias, not an external function name).
        # The rename resolution in lowering will translate it to the original name.
        rename_map = ctx.module_rename_map or {}
        all_alias_names = set()
        for unit_renames in rename_map.values():
            all_alias_names.update(unit_renames.keys())
        call_targets -= all_alias_names

        # ── file_id is available directly on each HirUnit ──
        file_id_map = {hu.source_file: hu.file_id for hu in h_units if hu.source_file}

        # ── Pre-compute per-file IMPLICIT rules ──
        unit_rules = ctx.unit_implicit_rules or {}

        # ── Build decls per source file ──
        result: Dict[str, List[str]] = {}
        # Group h_units by source_path
        sources = sorted({hu.source_file or "_unknown_" for hu in h_units})
        for source_path in sources:
            curr_norm = os.path.normpath(source_path)
            file_id = file_id_map.get(source_path, "")
            # Collect IMPLICIT rules for all units in this source file
            file_rules: Dict[str, str] = {}
            for (_fid, _uname), rules in unit_rules.items():
                if _fid == file_id:
                    file_rules.update(rules)
            decls: List[str] = []
            seen: Set[str] = set()

            # (A) EXTERNAL-declared functions
            for name, sym in gs.items():
                if not getattr(sym, 'is_external', False):
                    continue
                if name in all_param_names:
                    continue
                if name.upper() in INTRINSIC_NAMES:
                    continue
                # Skip if locally defined (the function body provides the correct impl)
                if name in h_unit_names:
                    continue
                ret = self._resolve_ret_type(name, sym, gs, impl_types, h_units, file_rules, alt_return_targets, array_result_funcs)
                n_args = call_arg_counts.get(name, 1)
                sig = emit_abi_fwd_decl(ret, name, n_args)
                if sig not in seen:
                    decls.append(sig)
                    seen.add(sig)

            # (B) Cross-file call targets
            for cname in call_targets:
                def_source = hs_sources.get(cname)
                if def_source and os.path.normpath(def_source) == curr_norm:
                    continue  # defined locally
                is_cross_file = bool(def_source and os.path.normpath(def_source) != curr_norm)
                # Cross-file calls: emit forward decl (no cross-file include mechanism exists yet)
                if not is_cross_file:
                    if cname in all_units_lower:
                        continue  # contained function (lambda, not ABI-exported)
                    if cname in all_param_names:
                        continue  # dummy argument (function pointer)
                    if cname in stmt_func_names:
                        continue  # statement function (lambda)
                    if any(cname in s for s in seen):
                        continue
                    if cname in struct_names:
                        continue
                ret = self._resolve_ret_type(cname, gs.get(cname), gs, impl_types, h_units, file_rules, alt_return_targets, array_result_funcs)
                n_args = self._get_param_count(cname, h_units, call_arg_counts, array_result_funcs)
                sig = emit_abi_fwd_decl(ret, cname, n_args)
                decls.append(sig)
                seen.add(sig)

            result[curr_norm] = decls

        ctx._external_fwd_decls = result
        return PassResult.success(input_data)

    @staticmethod
    def _resolve_ret_type(name: str, sym, gs: dict, impl_types: dict,
                          h_units: list, file_rules: dict = None,
                          alt_return_targets: Set[str] = None,
                          array_result_funcs: Set[str] = None) -> str:
        """Determine the C++ return type for a function name."""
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

        # 2) Check if it's a SUBROUTINE (with or without alternate returns)
        for hu in h_units:
            if hu.kind == HirUnitKind.SUBROUTINE and hu.name and hu.name.lower() == name:
                if any(hp.is_alternate_return for hp in hu.params):
                    return "f2c_integer"
                return "void"  # Regular subroutine → void

        # 3) Check if it's a SUBROUTINE ENTRY → void
        for hu in h_units:
            if hu.kind == HirUnitKind.SUBROUTINE:
                for entry in getattr(hu, 'entries', []):
                    if entry.name.lower() == name:
                        return "void"

        # 3b) Cross-file call target with alternate returns (detected from call sites)
        if alt_return_targets and name in alt_return_targets:
            return "f2c_integer"

        # 4) From implicit_types
        for (_fid, _uname), types in impl_types.items():
            if name in types:
                ct = types[name]
                if hasattr(ct, 'name') and ct.name:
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
    def _get_param_count(name: str, h_units: list, call_arg_counts: dict,
                         array_result_funcs: Set[str] = None) -> int:
        """Get param count for a function/subroutine from its definition.

        Uses the HirUnit definition when available, otherwise falls back
        to call-site counts.  Includes hidden CHARACTER*(*) length params
        and return buffer+length for CHARACTER*(*) functions.
        """
        from src.cpp_ir.cpp_types import CppStringType
        if array_result_funcs is None:
            array_result_funcs = set()
        name = name.lower()
        for hu in h_units:
            if hu.name and hu.name.lower() == name:
                real_params = [hp for hp in hu.params
                               if hp.name and not hp.is_alternate_return]
                hidden = sum(1 for hp in hu.params if hp.name and hp.is_assumed_char)
                extra = 0
                if (hu.kind == HirUnitKind.FUNCTION
                        and isinstance(hu.return_type, CppStringType)
                        and hu.return_type.length == -1):
                    extra = 2  # hidden return buffer + length
                if name in array_result_funcs:
                    extra += 1  # hidden result pointer
                return len(real_params) + hidden + extra
        for hu in h_units:
            for entry in getattr(hu, 'entries', []):
                if entry.name.lower() == name:
                    real_params = [hp for hp in entry.params
                                   if hp.name and not hp.is_alternate_return]
                    hidden = sum(1 for hp in entry.params if hp.name and hp.is_assumed_char)
                    return len(real_params) + hidden
        return call_arg_counts.get(name, 1)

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
