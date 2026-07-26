"""
ABI argument wrapping for call lowering.

Maps Fortran ABI classifications to CppIR expression wrappers.
This is the ONLY place that knows how to wrap a lowered expression
for the target calling convention — lowering modules delegate here
rather than inlining ABI decisions.

Architecture audit N-4: extracted from ``src/lowering/call_hir.py``.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Tuple

from src.cpp_ir.expressions import (
    CppExpression, CppDataRef, CppAddrOf, CppF2CArg,
    CppReinterpretCast, CppVariableRef, CppLiteral,
    CppFunctionCall,
)
from src.cpp_ir.nodes import CppStatement, CppVarDecl
from src.cpp_ir.cpp_types import CppFundamentalType


def wrap_call_arg(abi: str, arg_expr: CppExpression,
                  ea: object = None,
                  temp_counter: int = 0,
                  char_len: int = 0,
                  is_raw_ptr: bool = False,
                  ) -> Tuple[CppExpression, List[CppStatement], int, Optional[CppExpression]]:
    """Wrap a lowered call argument with ABI-appropriate CppIR wrappers.

    Args:
        abi: Fortran ABI classification (``"scalar"``, ``"array"``,
             ``"char_star"``, ``"literal"``, ``"external_func"``,
             ``"subroutine_dummy"``).
        arg_expr: Already-lowered CppExpression for this argument.
        ea: Original HIR expression (needed for ``char_star`` temp detection).
        temp_counter: Running counter for temporary variable names.
        char_len: Declared CHARACTER length (for ``char_star`` simple-var case).
        is_raw_ptr: If True, the expression is already a raw T* pointer
            (assumed-size array param) — pass through without wrapping.

    Returns:
        (wrapped_expr, extra_stmts, new_temp_counter, second_arg)
        - ``wrapped_expr`` — the ABI-wrapped call argument
        - ``extra_stmts`` — any CppVarDecl / temp statements
        - ``new_temp_counter`` — updated counter
        - ``second_arg`` — for ``char_star``, the second call arg
          (length): ``CppLiteral(char_len)`` or ``CppFunctionCall(.size())``.
          ``None`` for all other ABI types.
    """
    extra_stmts: List[CppStatement] = []
    tc = temp_counter
    second_arg: Optional[CppExpression] = None

    if abi == "char_star" and not _is_simple_var(ea):
        tc += 1
        temp_name = f"_f2c_cat_{tc}"
        if char_len > 0:
            # Fixed-length CHARACTER: create fstring<N> temporary which
            # matches the callee's fstring<N>& layout exactly.
            # deepf2c void* ABI encodes the length in the fstring<N> type,
            # so no hidden length argument is needed.
            extra_stmts.append(CppVarDecl(
                name=temp_name,
                type=CppFundamentalType("auto", 0),
                init_expr=CppFunctionCall(
                    name=f"f2c::fstring<{char_len}>",
                    args=[arg_expr])))
            wrapped = CppAddrOf(inner=CppVariableRef(name=temp_name))
            second_arg = None
        else:
            # CHARACTER*(*): use std::string for dynamic length
            extra_stmts.append(CppVarDecl(
                name=temp_name,
                type=CppFundamentalType("auto", 0),
                init_expr=CppFunctionCall(name="std::string", args=[arg_expr])))
            wrapped = CppDataRef(inner=CppVariableRef(name=temp_name))
            second_arg = CppFunctionCall(name=f"{temp_name}.size", args=[])
        return wrapped, extra_stmts, tc, second_arg

    elif abi == "char_star":
        wrapped = CppDataRef(inner=arg_expr)
        # Fixed-length CHARACTER needs no hidden length in deepf2c void* ABI.
        # Only assumed-length (CHARACTER*(*), char_len == 0) needs it.
        second_arg = None if char_len > 0 else CppLiteral(value=str(char_len))
        return wrapped, extra_stmts, tc, second_arg

    elif abi == "scalar":
        wrapped = CppAddrOf(inner=arg_expr)
        return wrapped, extra_stmts, tc, None

    elif abi == "array":
        if is_raw_ptr:
            wrapped = arg_expr  # raw T* pointer — pass through directly
        else:
            wrapped = CppDataRef(inner=arg_expr)
        return wrapped, extra_stmts, tc, None

    elif abi == "external_func":
        ea_name = ea.name.lower() if hasattr(ea, 'name') else ""
        wrapped = CppReinterpretCast(
            target_type="void*",
            inner=CppAddrOf(inner=CppVariableRef(name=f"{ea_name}_")))
        return wrapped, extra_stmts, tc, None

    elif abi == "external_dummy":
        # Dummy argument that is a function pointer — pass void* param directly
        ea_name = ea.name.lower() if hasattr(ea, 'name') else ""
        wrapped = CppVariableRef(name=f"_p_{ea_name}")
        return wrapped, extra_stmts, tc, None

    elif abi == "literal":
        wrapped = CppF2CArg(inner=arg_expr)
        return wrapped, extra_stmts, tc, None

    elif abi == "subroutine_dummy":
        wrapped = arg_expr
        return wrapped, extra_stmts, tc, None

    else:
        # Default: literal-style wrapping
        wrapped = CppF2CArg(inner=arg_expr)
        return wrapped, extra_stmts, tc, None


def _is_simple_var(expr) -> bool:
    """Check if a HIR expression is a simple variable reference."""
    from src.hir.nodes import HirVariable
    return isinstance(expr, HirVariable)
