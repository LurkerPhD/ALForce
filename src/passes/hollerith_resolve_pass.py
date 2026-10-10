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
from typing import Any, List, Optional, Set, TypeGuard

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.symbol_table import ScopedSymbolTable, unit_scope_key
from src.diagnostics import DiagnosticCollector
from src.passes.hir_utils import CONSTRUCT_BODY_ATTRS
from src.hir.nodes import (
    HirDataStmt, HirDataPair, HirLiteral,
    HirCall, HirFunctionCall, HirCallArg,
    HirBinaryOp, HirAssignment, HirVariable, HirExpr, HirArrayRef,
    HirDeclaration, HirStmt,
)
from src.cpp_ir.cpp_types import (
    CppArrayType, CppType,
    is_integer_cpp_type, is_float_cpp_type, is_fortran_character_cpp_type,
)


# ── Helpers ──────────────────────────────────────────────────────

def _is_character_type(cpp_type: Any) -> bool:
    """Check if a CppType is a CHARACTER (scalar or array) — shared predicate."""
    return is_fortran_character_cpp_type(cpp_type)


def _is_numeric_fundamental(cpp_type: Any) -> bool:
    """Check if a CppType is a numeric fundamental type (integer or float)."""
    return is_integer_cpp_type(cpp_type) or is_float_cpp_type(cpp_type)


def _is_hollerith_literal(expr: object) -> TypeGuard[HirLiteral]:
    """Check if an expression is a HOLLERITH literal.

    A ``TypeGuard``, not a plain ``bool``: every caller that asks this
    question immediately goes on to read ``.value``/``.lit_type`` — the
    fields the test just proved are there — or to pass the expression to a
    converter that requires a ``HirLiteral``.  Declaring the narrowing makes
    that precondition machine-checked instead of re-derived from a prose
    comment, and the ``HirLiteral``-only converters below can state their
    real parameter type.
    """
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


def _resolve_pair(pair: HirDataPair, global_symbols: ScopedSymbolTable) -> bool:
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

    cpp_type = _unwrap_array_element_type(getattr(sym, 'cpp_type', None))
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
            new_vals: List[HirExpr] = []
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


def _is_char_hollerith_binop_candidate(binop: HirBinaryOp,
                                      global_symbols: ScopedSymbolTable) -> bool:
    """Check if a HirBinaryOp has a HOLLERITH literal vs CHARACTER variable.

    When a HOLLERITH constant is compared with a CHARACTER variable, the
    HOLLERITH should be converted to a CHARACTER literal for correct
    character-string comparison semantics.

    Returns True when one operand is a HirVariable with CHARACTER type and
    the other is a HirLiteral with HOLLERITH type.
    """
    left, right = binop.left, binop.right

    # (char var OP hollerith literal)
    if isinstance(left, HirVariable) and isinstance(right, HirLiteral):
        if not _is_hollerith_literal(right):
            return False
        raw_name = left.name.lower()
        sym = global_symbols.get(raw_name)
        if sym is not None and _is_character_type(sym.cpp_type):
            return True

    # (hollerith literal OP char var)
    if isinstance(right, HirVariable) and isinstance(left, HirLiteral):
        if not _is_hollerith_literal(left):
            return False
        raw_name = right.name.lower()
        sym = global_symbols.get(raw_name)
        if sym is not None and _is_character_type(sym.cpp_type):
            return True

    return False


def _unwrap_array_element_type(cpp_type: Optional[CppType]) -> Optional[CppType]:
    """Unwrap a CppArrayType to its element type (scalars pass through).

    A HOLLERITH literal stored into an array element must be annotated with
    the *element* type: ``REAL HEAD(2,4)`` / ``4HAPPL`` → ``f2c_real`` so
    lowering emits ``f2c::hollerith<f2c_real>`` (bit-pattern memcpy) instead
    of ``f2c::hollerith<f2c_integer>`` (integral bit-shift, destroyed by the
    int→float conversion on assignment into a REAL array element).
    """
    if isinstance(cpp_type, CppArrayType):
        return cpp_type.element_type
    return cpp_type


def _assignment_element_type(assignment: HirAssignment,
                             global_symbols: ScopedSymbolTable) -> Optional[CppType]:
    """Resolve the element cpp_type of an assignment target.

    Supports scalar (HirVariable) and array-element (HirArrayRef) targets
    (e.g. ``FF(1) = 4H(I5`` stores the Hollerith bit pattern in a REAL
    array element).  Returns the element type (unwrapping CppArrayType),
    or None when the target is not a known variable.
    """
    target = assignment.target
    raw_name = None
    if isinstance(target, HirVariable):
        raw_name = target.name.lower()
    elif isinstance(target, HirArrayRef):
        raw_name = target.name.lower()
    if raw_name is None:
        return None
    sym = global_symbols.get(raw_name)
    if sym is None:
        return None
    return _unwrap_array_element_type(getattr(sym, 'cpp_type', None))


def _is_hollerith_numeric_assignment_candidate(assignment: HirAssignment,
                                               global_symbols: ScopedSymbolTable) -> bool:
    """Check if assignment target is numeric and value is HOLLERITH literal.

    In Fortran, ``REAL_VAR = 4HAAAA`` assigns the bit pattern of the
    Hollerith constant to the numeric variable.  This annotates the
    HOLLERITH literal with the target's cpp_type so lowering emits
    ``f2c::hollerith<f2c_real>("AAAA")`` (memcpy) instead of
    ``f2c::hollerith<f2c_integer>("AAAA")`` (integral bit-shift, which
    loses the bit pattern on integer→float conversion).
    """
    value = assignment.value
    if not isinstance(value, HirLiteral):
        return False
    if not _is_hollerith_literal(value):
        return False
    cpp_type = _assignment_element_type(assignment, global_symbols)
    return _is_numeric_fundamental(cpp_type)


def _is_hollerith_char_assignment_candidate(assignment: HirAssignment,
                                            global_symbols: ScopedSymbolTable) -> bool:
    """Check if assignment target is CHARACTER and value is HOLLERITH literal.

    In Fortran, ``CHARACTER_VAR = 4HABCD`` assigns the string content
    directly.  This detects HOLLERITH assigned to CHARACTER and converts
    the HOLLERITH literal to a CHARACTER literal.
    """
    value = assignment.value
    if not isinstance(value, HirLiteral):
        return False
    if not _is_hollerith_literal(value):
        return False
    cpp_type = _assignment_element_type(assignment, global_symbols)
    return _is_character_type(cpp_type)


def _transform_hollerith_to_character_inplace(literal: HirLiteral) -> None:
    """Convert a HOLLERITH HirLiteral to CHARACTER in-place."""
    h_str = str(literal.value)
    m = re.match(r'(\d+)H(.*)', h_str, re.IGNORECASE)
    if m:
        count = int(m.group(1))
        literal.value = m.group(2)[:count]
    literal.lit_type = "CHARACTER"
    literal.cpp_type = None


def _walk_expr(expr: HirExpr, global_symbols: ScopedSymbolTable) -> int:
    """Recursively walk an expression, converting HOLLERITH literals in
    binary operations that have a CHARACTER operand.

    Returns the number of conversions performed.
    """
    if isinstance(expr, HirBinaryOp):
        if _is_char_hollerith_binop_candidate(expr, global_symbols):
            left, right = expr.left, expr.right
            for side in (left, right):
                if _is_hollerith_literal(side):
                    _transform_hollerith_to_character_inplace(side)
                    return 1
        result = 0
        # ``left``/``right`` are Optional (a malformed binary op can leave one
        # unset); an absent side simply holds no literal to convert, so skip it
        # rather than recursing with None.
        for side in (expr.left, expr.right):
            if side is not None:
                result += _walk_expr(side, global_symbols)
        return result
    return 0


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


def _walk_stmt(stmt: HirStmt, global_symbols: ScopedSymbolTable) -> int:
    """Resolve HOLLERITH in one statement's data, args, and expressions."""
    converted = 0
    if isinstance(stmt, HirDataStmt):
        for pair in stmt.pairs:
            if _resolve_pair(pair, global_symbols):
                converted += 1
    elif isinstance(stmt, (HirCall, HirFunctionCall)):
        converted += _walk_call_args(stmt)
    elif isinstance(stmt, HirAssignment):
        # Both candidate predicates require the value to be a HirLiteral, so
        # the literal itself — not the Optional field — is what is transformed.
        value = stmt.value
        if isinstance(value, HirLiteral):
            if _is_hollerith_char_assignment_candidate(stmt, global_symbols):
                _transform_hollerith_to_character_inplace(value)
                converted += 1
            elif _is_hollerith_numeric_assignment_candidate(stmt, global_symbols):
                elem_type = _assignment_element_type(stmt, global_symbols)
                if elem_type is not None:
                    value.cpp_type = elem_type
                    converted += 1
    # Walk expressions embedded in statements (e.g., IF conditions)
    for attr in ('condition', 'start', 'end', 'step',
                 'while_condition', 'computed_expr',
                 'expression', 'low', 'high',
                 'target_substr_lo', 'target_substr_hi',
                 'file_expr'):
        child_expr = getattr(stmt, attr, None)
        if isinstance(child_expr, HirExpr):
            converted += _walk_expr(child_expr, global_symbols)
    # Walk expression lists (I/O lists, etc.)
    for attr in ('io_list',):
        expr_list = getattr(stmt, attr, None)
        if isinstance(expr_list, list):
            for i, child_expr in enumerate(expr_list):
                if isinstance(child_expr, HirExpr):
                    # Convert standalone HOLLERITH literals to CHARACTER.
                    if _is_hollerith_literal(child_expr):
                        _transform_hollerith_to_character_inplace(child_expr)
                        converted += 1
                    converted += _walk_expr(child_expr, global_symbols)
    # Walk nested bodies through the shared authority (round-21 audit, H-1)
    for attr in CONSTRUCT_BODY_ATTRS:
        children = getattr(stmt, attr, None)
        if isinstance(children, list):
            converted += _walk_body(children, global_symbols)
    # Descend into assignment values (may contain HirFunctionCall)
    if hasattr(stmt, 'value') and stmt.value is not None:
        val = stmt.value
        if isinstance(val, HirFunctionCall):
            converted += _walk_call_args(val)
    return converted


def _walk_body(body: list, global_symbols: ScopedSymbolTable) -> int:
    """Recursively walk HIR body, resolving HOLLERITH in each statement."""
    converted = 0
    for stmt in body:
        converted += _walk_stmt(stmt, global_symbols)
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
        "when the target is a CHARACTER variable "
        "(DATA pairs, declaration initializers, assignments, "
        "binary expressions, call arguments, I/O lists)"
    )
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = {"hir_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        """Walk HIR units and resolve HOLLERITH → CHARACTER for CHAR targets."""
        dc = DiagnosticCollector()
        hir_units: list = ctx.hir_units
        global_symbols = ctx.global_symbols

        if not hir_units:
            return PassResult.success(input_data, diagnostics=dc)

        total_converted = 0

        for hu in hir_units:
            global_symbols.set_current_unit(hu.name.lower(),
                file_id=hu.file_id or "")
            total_converted += _walk_body(hu.body, global_symbols)
            # Walk contained subprograms
            for contained in getattr(hu, 'contains', []):
                global_symbols.set_current_unit(
                    contained.name.lower(), host_key=unit_scope_key(hu),
                    file_id=hu.file_id or "")
                total_converted += _walk_body(contained.body, global_symbols)
        global_symbols.set_current_unit(None)

        # ── Walk declaration init_values (declaration initializers) ──
        # Declaration initializers like ``CHARACTER*4 var2 / 4HPOOL /`` store
        # the Hollerith literal as sym.init_value on HirSymbol within
        # HirDeclaration statements.  These are not DATA statements, so they
        # are not caught by _walk_body above.
        for hu in hir_units:
            for stmt in hu.body:
                if isinstance(stmt, HirDeclaration):
                    for sym in stmt.variables:
                        init_value = sym.init_value
                        if _is_hollerith_literal(init_value):
                            ct = getattr(sym, 'cpp_type', None)
                            if _is_character_type(ct):
                                sym.init_value = _hollerith_to_character(init_value)
                                total_converted += 1
                            elif _is_numeric_fundamental(ct):
                                init_value.cpp_type = ct
                                total_converted += 1
        if total_converted:
            dc.note("N004", f"Converted {total_converted} HOLLERITH literal(s) to CHARACTER")

        return PassResult.success(input_data, diagnostics=dc)
