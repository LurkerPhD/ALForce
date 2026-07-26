"""
Call ABI classifier pass.

Walks all HIR units and classifies each call argument's ABI class,
writing the result into ``HirCallArg.arg_abi``.

After this pass, lowering's ``_lower_hir_call`` can use the pre-classified
``arg_abi`` directly instead of re-deriving it from ctx.global_symbols,
ctx.assumed_char_params, etc.
"""

from __future__ import annotations
from typing import Dict, List

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirStmt, HirCall, HirCallArg,
    HirFunctionCall, HirExpr, HirVariable, HirLiteral,
)


class CallABIClassifierPass(Pass):
    """Classify call argument ABI onto HirCallArg.arg_abi.

    Input:  parse_result dict
    Output: same (side effect: HirCallArg.arg_abi set on all units)
    """

    name = "call-abi-classifier"
    description = "Classify CALL/function argument ABI (scalar/array/char_star/etc.)"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        h_units = getattr(ctx, 'hir_units', []) or []
        gs = getattr(ctx, 'global_symbols', {})
        unit_names = {hu.name.lower() for hu in h_units if hu.name}
        for hu in h_units:
            for entry in getattr(hu, 'entries', []):
                unit_names.add(entry.name.lower())

        # Build assumed-char index from HirUnit params (not ctx.assumed_char_params)
        # ac_index[callee_name] = set of param indices that are CHARACTER*(*)
        ac_index: Dict[str, set] = {}
        for hu in h_units:
            ac_set = {i for i, hp in enumerate(hu.params) if hp.is_assumed_char}
            if ac_set:
                ac_index[hu.name.lower()] = ac_set
            for entry in getattr(hu, 'entries', []):
                entry_ac = {i for i, hp in enumerate(entry.params) if hp.is_assumed_char}
                if entry_ac:
                    ac_index[entry.name.lower()] = entry_ac

        # Collect all unit param names for dummy-arg detection
        all_params: Dict[str, set] = {}
        for hu in h_units:
            all_params[hu.name.lower()] = {hp.name.lower() for hp in hu.params}

        for hu in h_units:
            self._classify_unit(hu, gs, unit_names, all_params, ac_index)

        return PassResult.success(input_data)

    def _classify_unit(self, hu: HirUnit, gs, unit_names, all_params, ac_index):
        current_params = {hp.name.lower() for hp in hu.params}
        current_name = hu.name.lower()
        for stmt in hu.body:
            self._classify_stmt(stmt, gs, unit_names, current_params, current_name,
                                all_params, ac_index)

    def _classify_stmt(self, node, gs, unit_names, current_params, current_name,
                        all_params, ac_index):
        if isinstance(node, HirCall):
            ac_set = ac_index.get(node.name.lower(), set())
            for i, a in enumerate(node.args):
                if not isinstance(a, HirCallArg):
                    continue
                a.arg_abi = self._classify_arg(a.expr, i, ac_set, gs,
                                               unit_names, current_params, all_params)
                if a.arg_abi == "char_star":
                    a.char_len = self._get_char_len(a.expr, gs)

        if isinstance(node, HirFunctionCall):
            ac_set = ac_index.get(node.name.lower(), set())
            for i, a in enumerate(node.args):
                if not isinstance(a, HirCallArg):
                    continue
                a.arg_abi = self._classify_arg(a.expr, i, ac_set, gs,
                                               unit_names, current_params, all_params)

        # Recurse into children
        for attr in ('body', 'then_body', 'else_body'):
            for s in getattr(node, attr, []) or []:
                self._classify_stmt(s, gs, unit_names,
                                    current_params, current_name, all_params, ac_index)
        if hasattr(node, 'args'):
            for a in node.args:
                ea = a.expr if isinstance(a, HirCallArg) else a
                if isinstance(ea, HirFunctionCall):
                    self._classify_stmt(ea, gs, unit_names,
                                        current_params, current_name, all_params, ac_index)

        # Also descend into HirAssignment values (which may contain HirFunctionCall)
        if hasattr(node, 'value') and node.value is not None:
            self._classify_stmt(node.value, gs, unit_names,
                                current_params, current_name, all_params, ac_index)

    def _classify_arg(self, expr, idx, ac_set, gs,
                       unit_names, current_params, all_params) -> str:
        """Classify a single call argument's ABI."""
        if expr is None:
            return "scalar"

        # CHARACTER*(*) param → char_star
        if idx in ac_set:
            if not isinstance(expr, HirVariable):
                return "char_star"
            return "char_star"

        # Literal or expression → literal
        if isinstance(expr, HirLiteral) or not isinstance(expr, HirVariable):
            return "literal"

        name = expr.name.lower()
        sym = gs.get(name)

        # EXTERNAL function → external_func
        if sym and sym.is_external:
            if name in current_params:
                # Dummy argument that is a function pointer — pass void* directly
                return "external_dummy"
            return "external_func"
        if name in unit_names:
            return "external_func"

        # Array → array
        if sym and sym.is_array:
            return "array"

        # Default: scalar (pass by pointer)
        return "scalar"

    @staticmethod
    def _get_char_len(expr, gs) -> int:
        """Get CHARACTER length for a HirExpr."""
        if isinstance(expr, HirVariable):
            sym = gs.get(expr.name.lower())
            if sym and sym.cpp_type and hasattr(sym.cpp_type, 'length'):
                return sym.cpp_type.length
        return 0
