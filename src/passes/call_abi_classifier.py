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
        assumed_char = getattr(ctx, 'assumed_char_params', {}) or {}
        unit_names = {hu.name.lower() for hu in h_units if hu.name}
        # Also ENTRY names
        for hu in h_units:
            for entry in getattr(hu, 'entries', []):
                unit_names.add(entry.name.lower())

        # Collect all unit param names for dummy-arg detection
        all_params: Dict[str, set] = {}
        for hu in h_units:
            all_params[hu.name.lower()] = {hp.name.lower() for hp in hu.params}

        for hu in h_units:
            self._classify_unit(hu, gs, assumed_char, unit_names, all_params)

        return PassResult.success(input_data)

    def _classify_unit(self, hu: HirUnit, gs, assumed_char, unit_names, all_params):
        """Classify all call args in a single HIR unit."""
        current_params = {hp.name.lower() for hp in hu.params}
        current_name = hu.name.lower()

        for stmt in hu.body:
            self._classify_stmt(stmt, gs, assumed_char, unit_names,
                                current_params, current_name, all_params)

    def _classify_stmt(self, node, gs, assumed_char, unit_names,
                        current_params, current_name, all_params):
        """Recursively classify call args in HIR statements."""
        if isinstance(node, HirCall):
            ac_set = set(assumed_char.get(node.name.lower(), []))
            for i, a in enumerate(node.args):
                if not isinstance(a, HirCallArg):
                    continue
                a.arg_abi = self._classify_arg(a.expr, i, ac_set, gs, assumed_char,
                                               unit_names, current_params, all_params)
                if a.arg_abi == "char_star":
                    a.char_len = self._get_char_len(a.expr, gs)

        if isinstance(node, HirFunctionCall):
            ac_set = set(assumed_char.get(node.name.lower(), []))
            for i, a in enumerate(node.args):
                if not isinstance(a, HirCallArg):
                    continue
                a.arg_abi = self._classify_arg(a.expr, i, ac_set, gs, assumed_char,
                                               unit_names, current_params, all_params)

        # Recurse into children
        for attr in ('body', 'then_body', 'else_body'):
            for s in getattr(node, attr, []) or []:
                self._classify_stmt(s, gs, assumed_char, unit_names,
                                    current_params, current_name, all_params)
        if hasattr(node, 'args'):
            for a in node.args:
                ea = a.expr if isinstance(a, HirCallArg) else a
                if isinstance(ea, HirFunctionCall):
                    self._classify_stmt(ea, gs, assumed_char, unit_names,
                                        current_params, current_name, all_params)

    def _classify_arg(self, expr, idx, ac_set, gs, assumed_char,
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
            return "external_func"
        if name in unit_names:
            return "external_func"

        # Array → array
        if sym and sym.is_array:
            return "array"

        # CHARACTER variable → char_star (via assumed_char_params lookup)
        for callee_name, indices in assumed_char.items():
            for i in indices:
                # Check all units' params
                for hu_name, params in all_params.items():
                    params_list = list(params)
                    if i < len(params_list) and params_list[i] == name:
                        return "char_star"

        return "scalar"

    @staticmethod
    def _get_char_len(expr, gs) -> int:
        """Get CHARACTER length for a HirExpr."""
        if isinstance(expr, HirVariable):
            sym = gs.get(expr.name.lower())
            if sym and sym.cpp_type and hasattr(sym.cpp_type, 'length'):
                return sym.cpp_type.length
        return 0
