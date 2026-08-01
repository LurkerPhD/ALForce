"""
Call ABI classifier pass.

Walks all HIR units and classifies each call argument's ABI class,
writing the result into ``HirCallArg.arg_abi``.

After this pass, lowering's ``_lower_hir_call`` can use the pre-classified
``arg_abi`` directly instead of re-deriving it from ctx.global_symbols,
ctx.assumed_char_params, etc.
"""

from __future__ import annotations
import re
from typing import Dict, List

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.passes.hir_utils import collect_hir_var_names
from src.cpp_ir.cpp_types import CppStringType as _CppStringType
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirStmt, HirCall, HirCallArg,
    HirFunctionCall, HirExpr, HirVariable, HirLiteral,
    HirArrayRef, HirDeclaration,
)


class CallABIClassifierPass(Pass):
    """Classify call argument ABI onto HirCallArg.arg_abi.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (side effect: HirCallArg.arg_abi set on all units)
    """

    name = "call-abi-classifier"
    description = "Classify CALL/function argument ABI (scalar/array/char_star/etc.)"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = {"hir_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        h_units = ctx.hir_units or []
        gs = ctx.global_symbols
        unit_names = {hu.name.lower() for hu in h_units if hu.name}
        for hu in h_units:
            for entry in getattr(hu, 'entries', []):
                unit_names.add(entry.name.lower())

        # Build assumed-char index from HirUnit params (not ctx.assumed_char_params)
        # ac_index[callee_name] = set of param indices that are CHARACTER*(*)
        ac_index: Dict[str, set] = {}
        # Also build full character param index (includes fixed-length CHARACTER)
        # char_index[callee_name] = {param_index: declared_char_len}
        char_index: Dict[str, Dict[int, int]] = {}
        for hu in h_units:
            ac_set = {i for i, hp in enumerate(hu.params) if hp.is_assumed_char}
            if ac_set:
                ac_index[hu.name.lower()] = ac_set
            char_param_dict: Dict[int, int] = {}
            for i, hp in enumerate(hu.params):
                if isinstance(hp.cpp_type, _CppStringType):
                    char_param_dict[i] = hp.cpp_type.length
            if char_param_dict:
                char_index[hu.name.lower()] = char_param_dict
            for entry in getattr(hu, 'entries', []):
                entry_ac = {i for i, hp in enumerate(entry.params) if hp.is_assumed_char}
                if entry_ac:
                    ac_index[entry.name.lower()] = entry_ac
                entry_char_dict: Dict[int, int] = {}
                for i, hp in enumerate(entry.params):
                    if isinstance(hp.cpp_type, _CppStringType):
                        entry_char_dict[i] = hp.cpp_type.length
                if entry_char_dict:
                    char_index[entry.name.lower()] = entry_char_dict

        # Collect all unit param names for dummy-arg detection
        all_params: Dict[str, set] = {}
        for hu in h_units:
            all_params[hu.name.lower()] = {hp.name.lower() for hp in hu.params}

        for hu in h_units:
            self._classify_unit(hu, gs, unit_names, all_params, ac_index, char_index)

        return PassResult.success(input_data)

    def _classify_unit(self, hu: HirUnit, gs, unit_names, all_params, ac_index, char_index):
        current_params = {hp.name.lower() for hp in hu.params}
        current_name = hu.name.lower()
        current_entry_names = {e.name.lower() for e in hu.entries}
        # Compute local names from this unit's own declarations (not gs, which is flat/global)
        local_arrays = set()
        local_vars = set()
        for stmt in hu.body:
            if isinstance(stmt, HirDeclaration):
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if getattr(sym, 'is_array', False):
                        local_arrays.add(vname)
                    if stmt.var_type not in ('EXTERNAL',):
                        local_vars.add(vname)
        # Names used as variables in a definitive variable context (DATA
        # targets, assignment targets, I/O list items, ...).  Call-argument
        # positions are excluded: a name appearing ONLY there may be a
        # procedure passed as a dummy argument, not a local variable.
        local_var_refs = collect_hir_var_names(hu.body, include_call_args=False)
        for stmt in hu.body:
            self._classify_stmt(stmt, gs, unit_names, current_params, current_name,
                                all_params, ac_index, char_index, current_entry_names,
                                local_arrays, local_vars, local_var_refs)

        # Also process contained procedures (module CONTAINS)
        for contained in (hu.contains or []):
            self._classify_unit(contained, gs, unit_names, all_params,
                                ac_index, char_index)

    def _classify_stmt(self, node, gs, unit_names, current_params, current_name,
                        all_params, ac_index, char_index, entry_names: set = None,
                        local_arrays: set = frozenset(), local_vars: set = frozenset(),
                        local_var_refs: set = frozenset()):
        if isinstance(node, HirCall):
            callee_char_dict = char_index.get(node.name.lower(), {})
            ac_set = ac_index.get(node.name.lower(), set())
            for i, a in enumerate(node.args):
                if not isinstance(a, HirCallArg):
                    continue
                declared_char_len = callee_char_dict.get(i, 0)
                a.arg_abi = self._classify_arg(a.expr, i, ac_set, gs,
                                                unit_names, current_params, all_params,
                                                declared_char_len=declared_char_len,
                                                current_name=current_name,
                                                entry_names=entry_names,
                                                local_arrays=local_arrays,
                                                local_vars=local_vars,
                                                local_var_refs=local_var_refs)
                if a.arg_abi == "char_star":
                    a.char_len = self._get_char_len(a.expr, gs, declared_char_len)

        if isinstance(node, HirFunctionCall):
            ac_set = ac_index.get(node.name.lower(), set())
            callee_char_dict = char_index.get(node.name.lower(), {})
            for i, a in enumerate(node.args):
                if not isinstance(a, HirCallArg):
                    continue
                declared_char_len = callee_char_dict.get(i, 0)
                a.arg_abi = self._classify_arg(a.expr, i, ac_set, gs,
                                                unit_names, current_params, all_params,
                                                declared_char_len=declared_char_len,
                                                current_name=current_name,
                                                entry_names=entry_names,
                                                local_arrays=local_arrays,
                                                local_vars=local_vars,
                                                local_var_refs=local_var_refs)
                if a.arg_abi == "char_star":
                    a.char_len = self._get_char_len(a.expr, gs, declared_char_len)

        # Recurse into children
        for attr in ('body', 'then_body', 'else_body'):
            for s in getattr(node, attr, []) or []:
                self._classify_stmt(s, gs, unit_names,
                                    current_params, current_name, all_params,
                                    ac_index, char_index, entry_names,
                                    local_arrays, local_vars, local_var_refs)
        if hasattr(node, 'args'):
            for a in node.args:
                ea = a.expr if isinstance(a, HirCallArg) else a
                if isinstance(ea, HirFunctionCall):
                    self._classify_stmt(ea, gs, unit_names,
                                        current_params, current_name, all_params,
                                        ac_index, char_index, entry_names,
                                        local_arrays, local_vars, local_var_refs)

        # Also descend into HirAssignment values (which may contain HirFunctionCall)
        if hasattr(node, 'value') and node.value is not None:
            self._classify_stmt(node.value, gs, unit_names,
                                current_params, current_name, all_params,
                                ac_index, char_index, entry_names,
                                local_arrays, local_vars, local_var_refs)

    def _classify_arg(self, expr, idx, ac_set, gs,
                       unit_names, current_params, all_params,
                       declared_char_len: int = 0,
                       current_name: str = "",
                       entry_names: set = None,
                       local_arrays: set = frozenset(),
                       local_vars: set = frozenset(),
                       local_var_refs: set = frozenset()) -> str:
        """Classify a single call argument's ABI."""
        if expr is None:
            return "scalar"

        # CHARACTER*(*) param → char_star (assumed-length: need hidden len)
        if idx in ac_set:
            # A non-character scalar passed to a CHARACTER*(*) dummy (the
            # NASTRAN "pass 0 for empty string" trick) is ABI-passed as a
            # null data pointer plus a zero hidden length — not as a string
            # temporary (see wrap_call_arg "char_star_null").
            if self._is_non_character_arg(expr, gs):
                return "char_star_null"
            return "char_star"

        # Non-assumed CHARACTER param with non-trivial expression
        # (e.g. substring) → char_star (need fstring<N> temporary)
        is_character_param = declared_char_len > 0
        if is_character_param and not isinstance(expr, HirVariable):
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
            if name == current_name or (entry_names and name in entry_names):
                return "scalar"  # function name in own body → return variable
            # Distinguish variable shadowing from function-as-argument:
            # if the name is declared locally in this unit, it's a variable ref.
            # Otherwise it's a function being passed as an argument.
            if name in current_params or name in local_vars or name in local_var_refs:
                return "scalar"
            return "external_func"

        # Array → array (check current unit's declarations, not flat gs which is shared)
        is_unit_array = (name in current_params and sym and sym.is_array) or name in local_arrays
        if is_unit_array:
            return "array"

        # Default: scalar (pass by pointer)
        return "scalar"

    @staticmethod
    def _is_non_character_arg(expr, gs) -> bool:
        """Whether the actual argument is definitively NOT a CHARACTER expression.

        Fortran compilers accept a non-character scalar where a
        CHARACTER*(*) dummy is declared (the NASTRAN convention of passing
        an integer 0 for an empty string).  Such an argument must be
        ABI-passed as a null data pointer plus a zero hidden length.
        When the type cannot be determined, returns False to keep the
        default ``char_star`` handling (character expression path).
        """
        if isinstance(expr, HirLiteral):
            return (expr.lit_type or "").upper() not in ("CHARACTER", "HOLLERITH")
        if isinstance(expr, HirVariable):
            sym = gs.get(expr.name.lower()) if gs else None
            if sym is None or getattr(sym, 'is_array', False):
                # Unknown type or array actual — keep the default char_star path.
                return False
            ct = getattr(sym, 'cpp_type', None)
            if ct is None:
                return False
            if isinstance(ct, _CppStringType):
                return False
            ft = (getattr(sym, 'fortran_type', '') or '').upper()
            if ft.startswith("CHARACTER"):
                return False
            return True
        return False

    @staticmethod
    def _get_char_len(expr, gs, declared_char_len: int = 0) -> int:
        """Get CHARACTER length for a HirExpr.

        Prefers the callee's declared parameter length; falls back to
        the actual argument's declared length for variable, array element,
        and string literal refs.
        """
        if declared_char_len > 0:
            return declared_char_len
        if isinstance(expr, HirLiteral) and expr.lit_type == "CHARACTER":
            s = str(expr.value)
            if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
                q = s[0]
                inner = s[1:-1]
                inner = inner.replace(q * 2, q)
                return len(inner)
            return len(s)
        if isinstance(expr, HirLiteral) and (expr.lit_type or "").upper() == "HOLLERITH":
            # Hollerith constant passed to a CHARACTER dummy: the byte count
            # (nH...) IS the character length of the resulting string.
            s = str(expr.value)
            m = re.match(r'(\d+)[Hh](.*)', s)
            if m:
                return int(m.group(1))
            return len(s)
        if isinstance(expr, HirVariable):
            sym = gs.get(expr.name.lower())
            if sym and sym.cpp_type:
                if hasattr(sym.cpp_type, 'length'):
                    return sym.cpp_type.length
                from src.cpp_ir.cpp_types import CppArrayType
                if isinstance(sym.cpp_type, CppArrayType) and hasattr(sym.cpp_type.element_type, 'length'):
                    return sym.cpp_type.element_type.length
        if isinstance(expr, HirArrayRef):
            sym = gs.get(expr.name.lower())
            if sym and sym.cpp_type:
                from src.cpp_ir.cpp_types import CppArrayType
                if isinstance(sym.cpp_type, CppArrayType) and hasattr(sym.cpp_type.element_type, 'length'):
                    return sym.cpp_type.element_type.length
        return 0
