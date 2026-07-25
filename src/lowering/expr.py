"""
Expression lowering: Fortran expressions → CppIR.

Stateless functions extracted from ``FortranToCppTransformer``.
The main entry point is ``transform_expr`` which dispatches by node type.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any, Callable

from src.cpp_ir.expressions import (CppExpression, CppLiteral, CppVariableRef,
    CppBinaryOp, CppUnaryOp, CppRawExpr, CppStringLiteral)
from src.cpp_ir.cpp_types import CppStringType
from src.abi.mangle import safe_ident as _safe_ident


# ═══════════════════════════════════════════════════════════════════
# Main entry point
# ═══════════════════════════════════════════════════════════════════

def transform_expr(node, symtab=None, contained_lambda_names=None) -> Optional[CppExpression]:
    """Transform a Fortran expression dict to a CppExpression.

    Args:
        node: Fortran expression node dict (from parser).
        symtab: SymbolTable for name/type lookups.
        contained_lambda_names: Set of names that are contained subprograms.

    Returns:
        CppExpression or None.
    """
    if node is None or not isinstance(node, dict):
        return None

    if contained_lambda_names is None:
        contained_lambda_names = set()

    ntype = node.get("__type__", "")
    rt = node.get("resolved_type", "")

    expr = None
    if ntype == "Literal":
        expr = _transform_literal(node, symtab)
    elif ntype == "Identifier":
        expr = CppVariableRef(name=node.get("name", "").lower())
    elif ntype == "BinaryOp":
        expr = _transform_binary_op(node, symtab, contained_lambda_names)
    elif ntype == "UnaryOp":
        expr = _transform_unary_op(node, symtab, contained_lambda_names)
    elif ntype == "ArrayRef":
        expr = _transform_array_ref(node, symtab, contained_lambda_names)
    elif ntype == "FunctionCall":
        expr = _transform_func_call(node, symtab, contained_lambda_names)
    elif ntype == "ArrayConstructor":
        expr = _transform_array_constructor(node, symtab, contained_lambda_names)
    elif ntype == "StringConcat":
        expr = _transform_string_concat(node, symtab, contained_lambda_names)
    elif ntype == "SubstringRef":
        expr = _transform_substring_ref(node, symtab, contained_lambda_names)

    if expr is not None and rt:
        expr.resolved_type = rt
    return expr


def expr_str(node, symtab=None, contained_lambda_names=None) -> Optional[str]:
    """Transform expression to C++ text string (bridge for string-based APIs)."""
    if node is None:
        return "0"  # Fortran colon/slice → default index 0 for compile
    e = transform_expr(node, symtab, contained_lambda_names)
    return e.render() if e is not None else None


# ═══════════════════════════════════════════════════════════════════
# Literal transformation
# ═══════════════════════════════════════════════════════════════════

def _transform_literal(node, symtab=None) -> Optional[CppExpression]:
    """Transform a Fortran literal to a CppExpression."""
    if not isinstance(node, dict):
        if isinstance(node, (int, float)):
            return CppLiteral(value=str(node), lit_type="INTEGER")
        return CppRawExpr(text=str(node)) if node is not None else None

    lit_type = node.get("lit_type", "INTEGER")
    value = node.get("value", "")

    if lit_type == "INTEGER":
        return CppLiteral(value=str(value), lit_type="INTEGER")
    elif lit_type in ("REAL", "DOUBLE"):
        v = str(value)
        if "." not in v and "e" not in v and "E" not in v:
            v += ".0"
        return CppLiteral(value=v, lit_type="REAL")
    elif lit_type == "COMPLEX":
        if isinstance(value, list) and len(value) >= 2:
            real_e = transform_expr(value[0], symtab)
            imag_e = transform_expr(value[1], symtab)
            real_s = real_e.render() if real_e else "0"
            imag_s = imag_e.render() if imag_e else "0"
            return CppRawExpr(text=f"f2c_complex({real_s}, {imag_s})")
        return CppRawExpr(text=f"f2c_complex({value})")
    elif lit_type == "LOGICAL":
        v = str(value).upper()
        val = "true" if v in (".TRUE.", ".T.", "T", "TRUE") else "false"
        return CppLiteral(value=val, lit_type="LOGICAL")
    elif lit_type == "CHARACTER":
        s = str(value)
        if s.startswith("'") and s.endswith("'"):
            s = s[1:-1]
            s = s.replace("''", "'")
        elif s.startswith('"') and s.endswith('"'):
            s = s[1:-1]
            s = s.replace('""', '"')
        s = s.replace("\\", "\\\\").replace('"', '\\"')
        return CppStringLiteral(value=f'"{s}"')
    elif lit_type == "HOLLERITH":
        val_str = str(value)
        import re
        m = re.match(r'(\d+)[Hh](.*)', val_str)
        if m:
            text = m.group(2)
            return CppRawExpr(text=f'f2c::hollerith<f2c_integer>("{text}")')
        return CppRawExpr(text=f'f2c::hollerith<f2c_integer>("{val_str}")')
    return CppRawExpr(text=str(value))


# ═══════════════════════════════════════════════════════════════════
# Binary / Unary operators
# ═══════════════════════════════════════════════════════════════════

def _transform_binary_op(node: dict, symtab=None,
                         contained_lambda_names=None) -> Optional[CppExpression]:
    """Transform a binary operation to a CppBinaryOp or CppRawExpr."""
    left = transform_expr(node.get("left"), symtab, contained_lambda_names)
    right = transform_expr(node.get("right"), symtab, contained_lambda_names)
    op = node.get("op", "").upper()

    if left is None or right is None:
        return None

    op_map = {
        "+": " + ", "-": " - ", "*": " * ", "/": " / ",
        ".EQ.": " == ", ".NE.": " != ", ".LT.": " < ", ".LE.": " <= ",
        ".GT.": " > ", ".GE.": " >= ",
        ".AND.": " && ", ".OR.": " || ",
        ".NOT.": "!",
        "==": " == ", "/=": " != ",
        "<": " < ", "<=": " <= ", ">": " > ", ">=": " >= ",
        "EQV.": " == ", ".NEQV.": " != ",
        ".EQV.": " == ", ".NEQV.": " != ",
    }

    if op == "**":
        ...
        right_node = node.get("right", {})
        is_int_power = (
            isinstance(right_node, dict)
            and right_node.get("__type__") == "Literal"
            and right_node.get("lit_type") == "INTEGER"
        )
        pow_fn = "f2c::pow_int" if is_int_power else "f2c::pow"
        return CppRawExpr(text=f"{pow_fn}({left.render()}, {right.render()})")

    if op == "//":
        left_s = left.render()
        right_s = right.render()
        if isinstance(left, CppStringLiteral) and isinstance(right, CppStringLiteral):
            return CppRawExpr(text=f"(std::string({left_s}) + {right_s})")
        return CppRawExpr(text=f"({left_s} + {right_s})")

    cpp_op = op_map.get(op)
    if cpp_op is None:
        return None

    return CppBinaryOp(left=left, op=cpp_op, right=right)


def _transform_unary_op(node: dict, symtab=None,
                        contained_lambda_names=None) -> Optional[CppExpression]:
    """Transform a unary operation to a CppUnaryOp."""
    operand = transform_expr(node.get("operand"), symtab, contained_lambda_names)
    op = node.get("op", "").upper()
    if operand is None:
        return None
    if op == "-":
        return CppUnaryOp(op="-", operand=operand)
    if op == ".NOT.":
        return CppUnaryOp(op="!", operand=operand)
    if op == "+":
        return CppUnaryOp(op="+", operand=operand)
    return None


# ═══════════════════════════════════════════════════════════════════
# Array reference / substring
# ═══════════════════════════════════════════════════════════════════

def _transform_array_ref(node: dict, symtab=None,
                         contained_lambda_names=None) -> Optional[CppExpression]:
    """Transform an array reference ``A(i, j)`` or substring ``S(i:j)``."""
    raw_name = node.get("name", "").lower()
    # Avoid Fortran intrinsic function name collisions
    from src.ast_nodes import FORTRAN_INTRINSIC_TO_C as _FITC, INTRINSIC_NAMES as _IN
    name = _safe_ident(raw_name)
    if raw_name.upper() in _FITC or raw_name.upper() in _IN:
        name = f"{raw_name}_"
    indices = node.get("indices", [])

    # Check if this is a substring reference (range index on CHARACTER var)
    v_sym = symtab.lookup(name) if symtab else None
    is_char_var = v_sym is not None and isinstance(v_sym.cpp_type, CppStringType)

    if is_char_var:
        if indices and isinstance(indices[0], list) and len(indices[0]) == 2:
            lo = expr_str(indices[0][0], symtab, contained_lambda_names)
            hi = expr_str(indices[0][1], symtab, contained_lambda_names)
        elif len(indices) == 2:
            lo = expr_str(indices[0], symtab, contained_lambda_names)
            hi = expr_str(indices[1], symtab, contained_lambda_names)
        else:
            lo = hi = None
        if lo and hi:
            return CppRawExpr(text=f"{name}.substr({lo}, {hi})")
        idx_strs = [_expr_idx(idx, symtab, contained_lambda_names) for idx in indices]
        return CppRawExpr(text=f"{name}({', '.join(idx_strs)})")
    else:
        has_range = any(isinstance(idx, list) for idx in indices)
        if has_range:
            # Multi-dimensional slice: use .slice({lo1, hi1}, {lo2, hi2})
            slice_args = []
            for idx in indices:
                if isinstance(idx, list):
                    lo = expr_str(idx[0], symtab, contained_lambda_names) or "1"
                    hi = expr_str(idx[1], symtab, contained_lambda_names) if len(idx) > 1 else lo
                    slice_args.append(f"{{{lo}, {hi}}}")
                else:
                    s = expr_str(idx, symtab, contained_lambda_names) or "1"
                    slice_args.append(f"{{{s}, {s}}}")
            return CppRawExpr(text=f"{name}.slice({', '.join(slice_args)})")
        idx_strs = []
        has_vec_subscript = False
        for idx in indices:
            if isinstance(idx, list):
                lo = expr_str(idx[0], symtab, contained_lambda_names)
                hi = expr_str(idx[1], symtab, contained_lambda_names)
                idx_strs.append(f"{lo or '1'}, {hi or '1'}")
            else:
                s = expr_str(idx, symtab, contained_lambda_names)
                # Check for vector subscript: index is an array variable
                if s and symtab and isinstance(idx, dict) and idx.get("__type__") == "Identifier":
                    i_name = idx.get("name", "").lower()
                    i_sym = symtab.lookup(i_name)
                    if i_sym and getattr(i_sym, 'is_array', False):
                        has_vec_subscript = True
                idx_strs.append(s or "?")
        if has_vec_subscript:
            return CppRawExpr(text=f"f2c::vector_subscript({name}, {', '.join(idx_strs)})")
        return CppRawExpr(text=f"{name}({', '.join(idx_strs)})")


def _transform_substring_ref(node: dict, symtab=None,
                              contained_lambda_names=None) -> Optional[CppExpression]:
    """Transform a substring reference ``S(i:j)`` to C++ expression."""
    name = _safe_ident(node.get("name", "").lower())
    start = node.get("start")
    end = node.get("end")
    lo = expr_str(start, symtab, contained_lambda_names) if start else None
    hi = expr_str(end, symtab, contained_lambda_names) if end else None
    # Check if name is a CHARACTER variable (has CppStringType in symtab,
    # but NOT CppArrayType whose element_type is CppStringType — those are
    # arrays of characters, accessed as array elements, not substrings).
    from src.cpp_ir.cpp_types import CppStringType, CppArrayType
    is_char = False
    if symtab:
        vs = symtab.lookup(name)
        if vs and isinstance(vs.cpp_type, CppStringType):
            is_char = True
        elif vs and isinstance(vs.cpp_type, CppArrayType):
            # Array of CHARACTER — not a CHARACTER variable; use array access
            is_char = False
    if is_char:
        if lo and hi:
            return CppRawExpr(text=f"{name}.substr({lo}, {hi})")
        if lo:
            # Open upper range: a(j:) → a.substr_from(j)
            return CppRawExpr(text=f"{name}.substr_from({lo})")
        if hi:
            # Open lower range: a(:7) → a.substr(1, 7)
            return CppRawExpr(text=f"{name}.substr(1, {hi})")
        return CppRawExpr(text=f"{name}({lo or '1'})")
    # Non-CHARACTER: treat as array element
    if lo and hi and lo == hi:
        return CppRawExpr(text=f"{name}({lo})")
    if lo and hi:
        return CppRawExpr(text=f"{name}({lo})")
    idx = lo or hi or "1"
    return CppRawExpr(text=f"{name}({idx})")


def _expr_idx(idx, symtab=None, contained_lambda_names=None) -> str:
    """Convert a single array index to string."""
    s = expr_str(idx, symtab, contained_lambda_names)
    return s or "?"


# ═══════════════════════════════════════════════════════════════════
# Function call
# ═══════════════════════════════════════════════════════════════════

def _transform_func_call(node: dict, symtab=None,
                         contained_lambda_names=None) -> Optional[CppExpression]:
    """Transform a function call to C++ expression.

    All name resolution goes through symtab.
    """
    name = node.get("name", "")
    args = node.get("args", [])
    low = name.lower()

    if contained_lambda_names is None:
        contained_lambda_names = set()

    arg_strs = []
    for a in args:
        s = expr_str(a, symtab, contained_lambda_names)
        if s is None:
            return None
        arg_strs.append(s)

    sym = symtab.lookup(name) if symtab else None

    # Intrinsic check first
    if sym and sym.sym_type == "INTRINSIC":
        c_name = sym.cpp_name or f"f2c::{low}"
        return CppRawExpr(text=f"{c_name}({', '.join(arg_strs)})")

    is_contained = low in contained_lambda_names

    # Variable may shadow intrinsic
    if sym and sym.sym_type == "VARIABLE" and sym.cpp_name:
        return CppRawExpr(text=f"{sym.cpp_name}({', '.join(arg_strs)})")

    if sym and sym.sym_type in ("SUBROUTINE", "FUNCTION"):
        if is_contained:
            wrapped = [f"f2c_arg({s})" for s in arg_strs]
            return CppRawExpr(text=f"{low}({', '.join(wrapped)})")
        return CppRawExpr(text=f"{low}_({', '.join(arg_strs)})")

    if sym and sym.sym_type == "VARIABLE":
        if is_contained:
            wrapped = [f"f2c_arg({s})" for s in arg_strs]
            return CppRawExpr(text=f"{low}({', '.join(wrapped)})")
        return CppRawExpr(text=f"{low}({', '.join(arg_strs)})")

    if node.get("is_intrinsic", False):
        c_name = sym.cpp_name if sym else f"f2c::{low}"
        return CppRawExpr(text=f"{c_name}({', '.join(arg_strs)})")

    if is_contained:
        wrapped = [f"f2c_arg({s})" for s in arg_strs]
        return CppRawExpr(text=f"{low}({', '.join(wrapped)})")
    return CppRawExpr(text=f"{low}_({', '.join(arg_strs)})")


# ═══════════════════════════════════════════════════════════════════
# Array constructor
# ═══════════════════════════════════════════════════════════════════

def _transform_array_constructor(node: dict, symtab=None,
                                 contained_lambda_names=None) -> Optional[CppExpression]:
    """Transform an array constructor ``(/1, 2, 3/)`` to initializer list ``{1, 2, 3}``."""
    values = node.get("values", [])
    parts = []
    for v in values:
        s = expr_str(v, symtab, contained_lambda_names)
        if s is not None:
            parts.append(s)
    if not parts:
        return None
    return CppRawExpr(text="{" + ", ".join(parts) + "}")


# ═══════════════════════════════════════════════════════════════════
# String concatenation
# ═══════════════════════════════════════════════════════════════════

def _transform_string_concat(node: dict, symtab=None,
                             contained_lambda_names=None) -> Optional[CppExpression]:
    """Transform string concatenation ``a // b`` to C++ ``a + b``."""
    left = node.get("left")
    right = node.get("right")
    left_e = transform_expr(left, symtab, contained_lambda_names)
    right_e = transform_expr(right, symtab, contained_lambda_names)
    if left_e is None or right_e is None:
        return None
    left_s = left_e.render()
    right_s = right_e.render()
    if isinstance(left_e, CppStringLiteral) and isinstance(right_e, CppStringLiteral):
        return CppRawExpr(text=f"(std::string({left_s}) + {right_s})")
    return CppRawExpr(text=f"({left_s} + {right_s})")


# ═══════════════════════════════════════════════════════════════════
# Dimension helper
# ═══════════════════════════════════════════════════════════════════

def dim_to_str(dim) -> str:
    """Convert a dimension bound (int, list, or str) to a string expression."""
    if isinstance(dim, list):
        if len(dim) == 2:
            lo = dim_to_str(dim[0])
            hi = dim_to_str(dim[1])
            if lo in ("*", ":") or hi in ("*", ":"):
                return "0"
            return f"({hi} - {lo} + 1)"
        return dim_to_str(dim[0]) if dim else "1"
    if isinstance(dim, int):
        return str(dim)
    if dim in ("*", ":"):
        return "0"
    return str(dim)
