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
from src.cpp_ir.cpp_types import CppFundamentalType, CppPointerType
from src.type_mapping import fstring_type_name


def wrap_call_arg(abi: str, arg_expr: CppExpression,
                  ea: object = None,
                  temp_counter: int = 0,
                  char_len: int = 0,
                  is_raw_ptr: bool = False,
                  callee_is_assumed_char: bool = False,
                  ) -> Tuple[CppExpression, List[CppStatement], int, Optional[CppExpression]]:
    """Wrap a lowered call argument with ABI-appropriate CppIR wrappers.

    Args:
        abi: Fortran ABI classification (``"scalar"``, ``"array"``,
             ``"char_star"``, ``"char_star_null"``, ``"literal"``,
             ``"external_func"``, ``"subroutine_dummy"``).
        arg_expr: Already-lowered CppExpression for this argument.
        ea: Original HIR expression (needed for ``char_star`` temp detection).
        temp_counter: Running counter for temporary variable names.
        char_len: Declared CHARACTER length (for ``char_star`` simple-var case).
        is_raw_ptr: If True, the expression is already a raw T* pointer
            (assumed-size array param) — pass through without wrapping.
        callee_is_assumed_char: If True, the callee parameter is CHARACTER*(*)
            and needs an explicit hidden length argument.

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

    if abi == "char_star":
        # COMMON CHARACTER members are already lowered to a void* cast by
        # call_hir (common_ref has no .data()) — pass through.
        from src.cpp_ir.expressions import CppReinterpretCast as _CRC
        if isinstance(arg_expr, _CRC) \
                and getattr(arg_expr, 'target_type', '') == 'void*':
            return arg_expr, extra_stmts, tc, None
        if _is_simple_var(ea) or _is_array_elem_var(ea):
            # Addressable lvalue: pass pointer into the actual storage.
            # No temporary copy needed — the callee reads/writes the original.
            wrapped = CppDataRef(inner=arg_expr)
            if callee_is_assumed_char:
                if char_len > 0:
                    # CHARACTER*(*) callee: explicitly pass the element length
                    # so the callee's resolve_len uses the correct stride.
                    second_arg = CppLiteral(value=str(char_len))
                elif _is_simple_var(ea) and isinstance(arg_expr, CppVariableRef):
                    # Assumed-length actual (e.g. a CHARACTER*(*) dummy or a
                    # variable-length CHARACTER): only the runtime length is
                    # known — pass the view's .size() so the callee's
                    # resolve_len restores the actual argument's length.
                    second_arg = CppFunctionCall(
                        name=f"{arg_expr.safe_name}.size", args=[])
                else:
                    # Unresolvable actual length: pass no hidden length
                    # (the callee falls back to its default).
                    second_arg = None
            else:
                # Fixed-length callee: no hidden length needed — the callee
                # uses its own declared length.
                second_arg = None
        else:
            # Non-addressable: need a temporary copy
            tc += 1
            temp_name = f"_f2c_cat_{tc}"
            if char_len > 0:
                extra_stmts.append(CppVarDecl(
                    name=temp_name,
                    type=CppFundamentalType("auto", 0),
                    init_expr=CppFunctionCall(
                        name=fstring_type_name(char_len),
                        args=[arg_expr])))
                wrapped = CppDataRef(inner=CppVariableRef(name=temp_name))
                second_arg = CppLiteral(value=str(char_len)) if callee_is_assumed_char else None
            else:
                # Unknown-length CHARACTER expression (e.g. TRIM, substring,
                # concatenation): materialize into a temporary and pass the
                # data pointer plus the runtime length.  `-1` is NOT usable
                # here — the temp (std::string / fstring_view) is not a
                # null-terminated C string, and `&temp` is not a char buffer.
                extra_stmts.append(CppVarDecl(
                    name=temp_name,
                    type=CppFundamentalType("auto", 0),
                    init_expr=arg_expr))
                wrapped = CppDataRef(inner=CppVariableRef(name=temp_name))
                second_arg = CppFunctionCall(
                    name=f"{temp_name}.size", args=[])
        return wrapped, extra_stmts, tc, second_arg

    elif abi == "char_star_null":
        # Non-character scalar passed to a CHARACTER*(*) dummy (NASTRAN
        # "pass 0 for empty string" trick): pass a null data pointer plus
        # a zero hidden length.  The callee sees a zero-length string.
        tc += 1
        temp_name = f"_f2c_cat_{tc}"
        extra_stmts.append(CppVarDecl(
            name=temp_name,
            type=CppPointerType(pointee_type=CppFundamentalType("void", 0)),
            init_expr=CppLiteral(value="nullptr")))
        wrapped = CppVariableRef(name=temp_name)
        second_arg = CppLiteral(value="0")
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
        from src.cpp_ir.emitter import emit_abi_func_name
        wrapped = CppReinterpretCast(
            target_type="void*",
            inner=CppAddrOf(inner=CppVariableRef(name=emit_abi_func_name(ea_name))))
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
    """True if *expr* is a HIR simple variable reference (addressable lvalue).

    Duck-typed instead of importing HIR classes: the ABI layer must not
    depend on ``src.hir`` (audit finding 16).  A HIR simple variable
    carries ``name`` and ``symbol`` (a resolved HirSymbol) and none of
    ``indices``/``args``/``start`` (array-element, call, and substring
    refs all have one of those).  ``symbol`` also excludes lowered
    CppIR nodes (CppVariableRef has no ``symbol``).
    """
    return (expr is not None
            and hasattr(expr, 'name')
            and hasattr(expr, 'symbol')
            and not hasattr(expr, 'indices')
            and not hasattr(expr, 'args')
            and not hasattr(expr, 'start'))


def _is_array_elem_var(expr) -> bool:
    """True if *expr* is a HIR array-element reference (addressable lvalue).

    Duck-typed: carries ``name``, ``symbol`` and ``indices`` (HirArrayRef).
    ``start`` must be absent — HirSubstringRef also carries
    name/symbol/indices but is a (start:end) substring, not an
    addressable whole element."""
    return (expr is not None
            and hasattr(expr, 'name')
            and hasattr(expr, 'symbol')
            and hasattr(expr, 'indices')
            and not hasattr(expr, 'start'))
