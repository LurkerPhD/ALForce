"""
HollerithResolvePass — convert HOLLERITH to CHARACTER for CHARACTER targets;
annotate HOLLERITH with target cpp_type for numeric targets.

In Fortran, a Hollerith constant (``nH...``) can initialize both INTEGER and
CHARACTER variables:

* For INTEGER/REAL targets: the bytes are packed into numeric storage
  (handled by ``CharToHollerithPass`` + runtime ``f2c::hollerith<T>``).
* For CHARACTER targets: the content is just a plain string literal.

This pass scans DATA statement pairs and:
  - Converts HOLLERITH literals to CHARACTER literals for CHARACTER targets.
  - Annotates HOLLERITH literals with the target cpp_type for numeric targets,
    so lowering produces ``f2c::hollerith<f2c_real>(...)`` when appropriate.

Must run after ``CharToHollerithPass`` (which handles the reverse:
CHARACTER→INTEGER → HOLLERITH) and before ``LowerToCppIRPass``.
"""

from __future__ import annotations
import re
from typing import Any, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.hir.nodes import (
    HirUnit, HirDataStmt, HirDataPair, HirLiteral,
    HirCall, HirFunctionCall, HirCallArg,
)
from src.cpp_ir.cpp_types import CppStringType, CppArrayType, CppFundamentalType


# ── Helpers ──────────────────────────────────────────────────────

def _is_character_type(cpp_type: Any) -> bool:
    """Check if a CppType is a CHARACTER (CppStringType or array thereof).

    Handles both scalar ``CHARACTER*N`` (CppStringType) and
    ``CHARACTER*N arr(M)`` (CppArrayType wrapping CppStringType).
    """
    if isinstance(cpp_type, CppStringType):
        return True
    if isinstance(cpp_type, CppArrayType):
        return _is_character_type(cpp_type.element_type)
    return False


def _is_numeric_fundamental(cpp_type: Any) -> bool:
    """Check if a CppType is a numeric fundamental type (integer or float)."""
    if not isinstance(cpp_type, CppFundamentalType):
        return False
    name = cpp_type.name or ""
    return (name in ("f2c_integer",) or name.startswith("f2c_i") or
            name.startswith("f2c_r") or name == "f2c_double")


def _is_hollerith_literal(expr: Any) -> bool:
    """Check if an expression is a HOLLERITH literal."""
    return isinstance(expr, HirLiteral) and (expr.lit_type or "").upper() == "HOLLERITH"


def _hollerith_to_character(expr: HirLiteral) -> HirLiteral:
    """Convert a HOLLERITH literal to a CHARACTER literal.

    ``HirLiteral(value="4H****", lit_type="HOLLERITH")`` →
    ``HirLiteral(value="****", lit_type="CHARACTER")``
    """
    h_str = str(expr.value)
    m = re.match(r'(\d+)H(.*)', h_str, re.IGNORECASE)
    if m:
        count = int(m.group(1))
        chars = m.group(2)[:count]
    else:
        # Fallback: treat entire value as content
        chars = h_str

    return HirLiteral(
        value=chars,
        lit_type="CHARACTER",
    )


def _resolve_pair(pair: HirDataPair, global_symbols: dict) -> bool:
    """Resolve HOLLERITH literals for a DATA pair.

    For CHARACTER targets: convert HOLLERITH→CHARACTER literal.
    For numeric targets (INTEGER/REAL): annotate HOLLERITH with target cpp_type
    so lowering uses the correct template parameter.

    Returns True if any conversion/annotation was performed.
    """
    target_base = pair.target.split('(')[0].lower() if '(' in pair.target else pair.target.lower()
    sym = global_symbols.get(target_base)
    if sym is None:
        return False

    cpp_type = getattr(sym, 'cpp_type', None)
    if cpp_type is None:
        return False

    converted = False

    if _is_character_type(cpp_type):
        # CHARACTER target: convert HOLLERITH → CHARACTER
        if pair.value is not None and _is_hollerith_literal(pair.value):
            pair.value = _hollerith_to_character(pair.value)
            converted = True

        # Convert array values
        if pair.array_values:
            new_vals = []
            for av in pair.array_values:
                if _is_hollerith_literal(av):
                    new_vals.append(_hollerith_to_character(av))
                    converted = True
                else:
                    new_vals.append(av)
            pair.array_values = new_vals

    elif _is_numeric_fundamental(cpp_type):
        # Numeric target: annotate HOLLERITH with target cpp_type
        if pair.value is not None and _is_hollerith_literal(pair.value):
            pair.value.cpp_type = cpp_type
            converted = True

        if pair.array_values:
            for av in pair.array_values:
                if _is_hollerith_literal(av):
                    av.cpp_type = cpp_type
                    converted = True

    return converted


def _resolve_call_arg(arg: HirCallArg) -> bool:
    """Resolve HOLLERITH literals in call arguments.

    When a HOLLERITH literal is passed to a CHARACTER dummy parameter
    (identified by ``arg_abi == "char_star"``), convert it to a CHARACTER
    literal so lowering emits a plain string instead of
    ``f2c::hollerith<T>(...)``.
    """
    if arg.arg_abi == "char_star" and _is_hollerith_literal(arg.expr):
        arg.expr = _hollerith_to_character(arg.expr)
        return True
    return False


def _walk_call_args(node: Any) -> int:
    """Walk call/function-call args, resolving HOLLERITH for CHARACTER params."""
    converted = 0
    args = getattr(node, 'args', [])
    for a in args:
        if isinstance(a, HirCallArg):
            if _resolve_call_arg(a):
                converted += 1
            # Recurse into nested HirFunctionCall args
            if isinstance(a.expr, HirFunctionCall):
                converted += _walk_call_args(a.expr)
    return converted


def _walk_body(body: list, global_symbols: dict) -> int:
    """Recursively walk HIR body, resolving HOLLERITH in DATA pairs and call args."""
    converted = 0
    for stmt in body:
        if isinstance(stmt, HirDataStmt):
            for pair in stmt.pairs:
                if _resolve_pair(pair, global_symbols):
                    converted += 1
        elif isinstance(stmt, HirCall):
            converted += _walk_call_args(stmt)
        elif isinstance(stmt, HirFunctionCall):
            converted += _walk_call_args(stmt)
        # Walk nested bodies
        for attr in ('then_body', 'else_body', 'body'):
            children = getattr(stmt, attr, None)
            if isinstance(children, list):
                converted += _walk_body(children, global_symbols)
        # Descend into assignment values (may contain HirFunctionCall)
        if hasattr(stmt, 'value') and stmt.value is not None:
            val = stmt.value
            if isinstance(val, HirFunctionCall):
                converted += _walk_call_args(val)
    return converted


# ── Pass ──────────────────────────────────────────────────────────

class HollerithResolvePass(Pass):
    """Resolve HOLLERITH literals based on target variable type.

    When a HOLLERITH constant initializes a CHARACTER variable (via DATA
    statements), this pass converts the HOLLERITH literal to a CHARACTER
    literal so the downstream lowering emits a plain C++ string literal
    instead of ``f2c::hollerith<f2c_integer>(...)``.
    """

    name = "hollerith-resolve"
    description = (
        "Convert HOLLERITH literals to CHARACTER literals "
        "when the DATA target is a CHARACTER variable"
    )
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = {"hir_units"}
    preserves: Set[str] = set()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        """Walk HIR units and resolve HOLLERITH → CHARACTER for CHAR targets."""
        dc = DiagnosticCollector()
        hir_units: list = ctx.hir_units
        global_symbols = ctx.global_symbols

        if not hir_units:
            return PassResult.success(input_data, diagnostics=dc)

        total_converted = 0

        for hu in hir_units:
            total_converted += _walk_body(hu.body, global_symbols)
            # Walk contained subprograms
            for contained in getattr(hu, 'contains', []):
                total_converted += _walk_body(contained.body, global_symbols)

        if total_converted:
            dc.note("N004", f"Converted {total_converted} HOLLERITH literal(s) to CHARACTER")

        return PassResult.success(input_data, diagnostics=dc)
