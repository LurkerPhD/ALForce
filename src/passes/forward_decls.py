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
from src.hir.nodes import HirUnitKind


class ForwardDeclPass(Pass):
    """Resolve forward declarations for external/cross-file calls.

    Input:  parse_result dict
    Output: same (side effect: ctx._external_fwd_decls populated)
    """

    name = "forward-decls"
    description = "Pre-compute external/cross-file forward declarations"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        from src.ast_nodes import INTRINSIC_NAMES
        gs = getattr(ctx, 'global_symbols', {}) or {}
        h_units = getattr(ctx, 'hir_units', []) or []
        impl_types = getattr(ctx, 'implicit_types', {}) or {}

        # ── Build call arg counts ──
        call_arg_counts: Dict[str, int] = {}
        for hu in h_units:
            self._count_call_args(hu, call_arg_counts)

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
        for intrinsic in ('flush',):
            if intrinsic not in {hu.name.lower() for hu in h_units if hu.name}:
                all_units_lower.discard(intrinsic)

        # ── Collect all call targets ──
        call_targets: Set[str] = set()
        for hu in h_units:
            for s in hu.body:
                nm = type(s).__name__
                if nm == 'HirCall' and hasattr(s, 'name'):
                    call_targets.add(s.name.lower())
                self._collect_func_calls(s, call_targets)
        call_targets -= {n.lower() for n in INTRINSIC_NAMES}

        # ── Build source_path → file_id map ──
        file_id_map = {}
        for finfo in input_data.get("files", []):
            file_id_map[finfo.get("source_path", "")] = finfo.get("id", "")

        # ── Build decls per source file ──
        result: Dict[str, List[str]] = {}
        # Group h_units by source_path
        sources = sorted({hu.source_file or "_unknown_" for hu in h_units})
        for source_path in sources:
            curr_norm = os.path.normpath(source_path)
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
                ret = self._resolve_ret_type(name, sym, gs, impl_types, h_units)
                n_args = call_arg_counts.get(name, 1)
                sig = f"{ret} F2C_ABI_PROC({name})({', '.join(['void*'] * n_args)});"
                if sig not in seen:
                    decls.append(sig)
                    seen.add(sig)

            # (B) Cross-file call targets
            for cname in call_targets:
                def_source = hs_sources.get(cname)
                if def_source and os.path.normpath(def_source) == curr_norm:
                    continue  # defined locally
                if def_source and os.path.normpath(def_source) != curr_norm:
                    continue  # defined in another file (cross-file include handles it)
                if any(cname in s for s in seen):
                    continue
                ret = self._resolve_ret_type(cname, gs.get(cname), gs, impl_types, h_units)
                n_args = call_arg_counts.get(cname, 1)
                sig = f"{ret} F2C_ABI_PROC({cname})({', '.join(['void*'] * n_args)});"
                decls.append(sig)
                seen.add(sig)

            result[curr_norm] = decls

        ctx._external_fwd_decls = result
        return PassResult.success(input_data)

    @staticmethod
    def _resolve_ret_type(name: str, sym, gs: dict, impl_types: dict,
                          h_units: list) -> str:
        """Determine the C++ return type for a function name."""
        from src.cpp_ir.cpp_types import CppStringType

        # 1) From HirSymbol.cpp_type
        if sym and not is_void_cpp_type(sym.cpp_type):
            # CppStringType: CHARACTER function → hidden-parameter ABI → void
            if isinstance(sym.cpp_type, CppStringType):
                return "void"
            if hasattr(sym.cpp_type, 'name'):
                return sym.cpp_type.name

        # 2) Check if it's a SUBROUTINE ENTRY → void
        for hu in h_units:
            if hu.kind == HirUnitKind.SUBROUTINE:
                for entry in getattr(hu, 'entries', []):
                    if entry.name.lower() == name:
                        return "void"

        # 3) From implicit_types
        for (_fid, _uname), types in impl_types.items():
            if name in types:
                ct = types[name]
                if hasattr(ct, 'name') and ct.name:
                    return ct.name

        # 4) Implicit typing: I-N → integer, others → real
        return "f2c_integer" if name and name[0] in 'ijklmn' else "f2c_real"

    @staticmethod
    def _count_call_args(hu, result: dict):
        """Count max call args per function name."""
        from src.hir.nodes import HirFunctionCall
        def _scan(n):
            if isinstance(n, HirFunctionCall):
                nm = n.name.lower()
                cnt = len(n.args)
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

    @staticmethod
    def _collect_func_calls(node, result: set):
        """Recursively collect HirFunctionCall names."""
        from src.hir.nodes import HirFunctionCall, HirAssignment, HirIf, HirDoLoop
        from src.ast_nodes import INTRINSIC_NAMES
        if isinstance(node, HirFunctionCall):
            if not node.is_intrinsic and node.name.upper() not in INTRINSIC_NAMES:
                result.add(node.name.lower())
        if isinstance(node, HirAssignment):
            ForwardDeclPass._collect_func_calls(node.target, result)
            ForwardDeclPass._collect_func_calls(node.value, result)
        if isinstance(node, HirIf):
            ForwardDeclPass._collect_func_calls(node.condition, result)
            for s in node.then_body: ForwardDeclPass._collect_func_calls(s, result)
            for s in node.else_body: ForwardDeclPass._collect_func_calls(s, result)
        if isinstance(node, HirDoLoop):
            ForwardDeclPass._collect_func_calls(node.start, result)
            ForwardDeclPass._collect_func_calls(node.end, result)
            for s in node.body: ForwardDeclPass._collect_func_calls(s, result)
        if hasattr(node, 'body') and isinstance(node.body, list):
            for s in node.body: ForwardDeclPass._collect_func_calls(s, result)
        if hasattr(node, 'target'): ForwardDeclPass._collect_func_calls(node.target, result)
        if hasattr(node, 'value'): ForwardDeclPass._collect_func_calls(node.value, result)
        if hasattr(node, 'args'):
            for a in node.args:
                ForwardDeclPass._collect_func_calls(a.expr if hasattr(a, 'expr') else a, result)
