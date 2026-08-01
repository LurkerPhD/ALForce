"""
CharToHollerithPass — detect CHARACTER literal → INTEGER/REAL assignment or
comparison, and convert the CHARACTER literal to a HOLLERITH literal.

In Fortran, assigning a character literal to an integer or real variable is a
Hollerith-style assignment: the character bytes are packed into the
variable's storage.  For example::

    INTEGER NM1
    NM1 = 'RBE1'     ! pack "RBE1" into the integer
    REAL RA
    RA = "4H1234"    ! pack "1234" into the real
    IF (RA == "4H1234") THEN ... ENDIF

This pass detects such assignments and comparisons in the HIR and converts the
CHARACTER literal to a HOLLERITH literal so the downstream lowering
produces ``f2c::hollerith<T>("...")`` with the correct type T.

Must run after ``DeclResolutionPass`` — all ``HirSymbol.cpp_type``
must be fully resolved.  Runs before ``LowerToCppIRPass``.
"""

from __future__ import annotations
from typing import Any, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.hir.nodes import (
    HirUnit, HirAssignment, HirLiteral, HirVariable, HirExpr, HirBinaryOp,
    HirDeclaration,
)
from src.cpp_ir.cpp_types import CppFundamentalType, CppStringType


# ── Type helpers ──────────────────────────────────────────────────

def _is_integer_fundamental(cpp_type: Any) -> bool:
    """Check if a CppType is a fundamental integer type."""
    if not isinstance(cpp_type, CppFundamentalType):
        return False
    name = cpp_type.name or ""
    # f2c_integer, f2c_i1, f2c_i2, f2c_i4, f2c_i8
    return name in ("f2c_integer",) or name.startswith("f2c_i")


def _is_float_fundamental(cpp_type: Any) -> bool:
    """Check if a CppType is a fundamental floating-point type."""
    if not isinstance(cpp_type, CppFundamentalType):
        return False
    name = cpp_type.name or ""
    # f2c_real, f2c_r4, f2c_r8, f2c_r16, f2c_double
    return name.startswith("f2c_r") or name == "f2c_double"


def _is_numeric_fundamental(cpp_type: Any) -> bool:
    """Check if a CppType is a numeric (integer or float) type."""
    return _is_integer_fundamental(cpp_type) or _is_float_fundamental(cpp_type)


def _is_character_type(cpp_type: Any) -> bool:
    """Check if a CppType is a CHARACTER (CppStringType)."""
    return isinstance(cpp_type, CppStringType)


# ── Assignment check ──────────────────────────────────────────────

def _is_hollerith_assignment_candidate(assignment: HirAssignment,
                                       global_symbols: dict,
                                       local_symbols: dict = None) -> bool:
    """Check if this assignment is a CHARACTER→numeric Hollerith candidate.

    Returns True when:
      - target is a HirVariable with a numeric (integer or float) cpp_type
      - value is a HirLiteral with lit_type == "CHARACTER"

    Uses ``local_symbols`` first (per-unit scope) before falling back
    to flat ``global_symbols``, so that locally-declared CHARACTER
    variables are not confused with same-named numeric variables in
    other subprograms.
    """
    target = assignment.target
    value = assignment.value

    if not isinstance(target, HirVariable):
        return False
    if not isinstance(value, HirLiteral):
        return False

    # Check value: must be a CHARACTER literal
    lit_type = (value.lit_type or "").upper()
    if lit_type != "CHARACTER":
        return False

    # Check target symbol: prefer local scope, then fall back to global
    raw_name = target.name.lower()
    if local_symbols and raw_name in local_symbols:
        local_type = local_symbols[raw_name]
        # If locally declared as CHARACTER, never convert to Hollerith
        if _is_character_type(local_type):
            return False
        # If locally declared as numeric, it's a candidate
        if _is_numeric_fundamental(local_type):
            return True
        # Otherwise fall through to global check

    # Fall back to flat global_symbols
    sym = global_symbols.get(raw_name)
    if sym is None:
        return False
    if not _is_numeric_fundamental(sym.cpp_type):
        return False

    return True


# ── Expression check (binary ops) ─────────────────────────────────

def _is_hollerith_expr_candidate(binop: HirBinaryOp,
                                 global_symbols: dict,
                                 local_symbols: dict = None) -> bool:
    """Check if a HirBinaryOp has a CHARACTER literal vs numeric variable.

    Returns True when one operand is a HirVariable with numeric type and
    the other is a HirLiteral with CHARACTER type.

    Uses ``local_symbols`` first (per-unit scope) before falling back
    to flat ``global_symbols``.
    """
    left, right = binop.left, binop.right

    def _var_is_numeric(var: HirVariable) -> bool:
        """Check if a HirVariable has numeric type (local scope first)."""
        raw_name = var.name.lower()
        if local_symbols and raw_name in local_symbols:
            lt = local_symbols[raw_name]
            if _is_character_type(lt):
                return False
            if _is_numeric_fundamental(lt):
                return True
        sym = global_symbols.get(raw_name)
        return sym is not None and _is_numeric_fundamental(sym.cpp_type)

    # (numeric var OP character literal)
    if isinstance(left, HirVariable) and isinstance(right, HirLiteral):
        lit_type = (right.lit_type or "").upper()
        if lit_type != "CHARACTER":
            return False
        if _var_is_numeric(left):
            return True

    # (character literal OP numeric var)
    if isinstance(right, HirVariable) and isinstance(left, HirLiteral):
        lit_type = (left.lit_type or "").upper()
        if lit_type != "CHARACTER":
            return False
        if _var_is_numeric(right):
            return True

    return False


def _get_expr_target_type(binop: HirBinaryOp,
                          global_symbols: dict,
                          local_symbols: dict = None) -> CppFundamentalType:
    """Get the numeric target cpp_type from the variable side of a binary op.

    Assumes _is_hollerith_expr_candidate returned True.
    Uses ``local_symbols`` first, then falls back to ``global_symbols``.
    """
    left, right = binop.left, binop.right
    for side in (left, right):
        if isinstance(side, HirVariable):
            raw_name = side.name.lower()
            if local_symbols and raw_name in local_symbols:
                lt = local_symbols[raw_name]
                if _is_numeric_fundamental(lt):
                    return lt
            sym = global_symbols.get(raw_name)
            if sym is not None and _is_numeric_fundamental(sym.cpp_type):
                return sym.cpp_type
    return None


# ── Literal transformation ────────────────────────────────────────

def _char_value_to_hollerith(char_literal: HirLiteral) -> str:
    """Convert a CHARACTER literal value to ``NHRBE1`` Hollerith format.

    Input: ``"'RBE1'"`` or ``'"RBE1"'`` (with surrounding quotes)
    Output: ``"4HRBE1"``
    """
    s = str(char_literal.value)
    # Strip surrounding quotes
    if (s.startswith("'") and s.endswith("'")) or \
       (s.startswith('"') and s.endswith('"')):
        quote = s[0]
        s = s[1:-1]
        s = s.replace(quote * 2, quote)

    # Compute Hollerith length + content
    count = len(s)
    return f"{count}H{s}"


def _transform_literal(literal: HirLiteral, target_cpp_type: CppFundamentalType) -> None:
    """Transform a CHARACTER HirLiteral to HOLLERITH in-place.

    Sets ``lit_type`` to ``"HOLLERITH"``, reformats the value, and
    stores the target ``cpp_type`` so lowering picks the right template.
    """
    literal.lit_type = "HOLLERITH"
    literal.value = _char_value_to_hollerith(literal)
    literal.cpp_type = target_cpp_type


def _transform_assignment(assignment: HirAssignment, global_symbols: dict) -> None:
    """Transform a CHARACTER→numeric assignment in-place."""
    value = assignment.value
    if not isinstance(value, HirLiteral):
        return

    raw_name = assignment.target.name.lower()
    sym = global_symbols.get(raw_name)
    if sym is None:
        return

    _transform_literal(value, sym.cpp_type)


# ── Expression walk ───────────────────────────────────────────────

def _walk_expr(expr: HirExpr, global_symbols: dict,
               local_symbols: dict = None) -> int:
    """Recursively walk an expression, converting CHARACTER literals in
    binary operations that have a numeric operand.

    Uses ``local_symbols`` for per-scope variable type resolution.
    Returns the number of conversions performed.
    """
    if isinstance(expr, HirBinaryOp):
        if _is_hollerith_expr_candidate(expr, global_symbols, local_symbols):
            target_type = _get_expr_target_type(expr, global_symbols, local_symbols)
            # Find the CHARACTER literal side and convert it
            left, right = expr.left, expr.right
            for side in (left, right):
                if isinstance(side, HirLiteral) and \
                   (side.lit_type or "").upper() == "CHARACTER":
                    _transform_literal(side, target_type)
                    return 1
        # Recurse into both sides
        result = 0
        result += _walk_expr(expr.left, global_symbols, local_symbols)
        result += _walk_expr(expr.right, global_symbols, local_symbols)
        return result
    return 0


# ── Pass ──────────────────────────────────────────────────────────

class CharToHollerithPass(Pass):
    """Detect CHARACTER→INTEGER/REAL assignments/comparisons and convert
    to Hollerith constants.

    In Fortran::

        INTEGER nm1
        nm1 = 'RBE1'   ! Hollerith: pack "RBE1" into integer storage
        REAL ra
        ra = "4H1234"  ! Hollerith: pack "1234" into real storage
        IF (ra == "4H1234") THEN ... ENDIF

    After this pass, the HIR literal is tagged ``HOLLERITH`` and the
    lowering ``_lower_literal`` produces ``f2c::hollerith<T>("...")``
    where T matches the target variable type.
    """

    name = "char-to-hollerith"
    description = (
        "Detect CHARACTER literal → INTEGER/REAL assignment or comparison "
        "and convert to HOLLERITH representation"
    )
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = {"hir_units"}
    preserves: Set[str] = set()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        """Walk HIR units and transform CHARACTER→numeric assignments/comparisons."""
        dc = DiagnosticCollector()
        hir_units: list = ctx.hir_units
        global_symbols = ctx.global_symbols

        if not hir_units:
            return PassResult.success(input_data, diagnostics=dc)

        transformed = 0

        def _walk_body(body: list, local_symbols: dict = None) -> None:
            """Recursively walk a body list, transforming statements and expressions.

            ``local_symbols`` carries per-scope variable type information so that
            variables declared locally as CHARACTER are not confused with
            same-named numeric variables in other scopes via flat ``global_symbols``.
            """
            nonlocal transformed
            # Build local symbols from HirDeclaration statements in this body
            local_symbols = local_symbols or {}
            for stmt in body:
                if isinstance(stmt, HirDeclaration):
                    for sym in stmt.variables:
                        name = sym.name.lower()
                        if name and sym.cpp_type is not None:
                            local_symbols[name] = sym.cpp_type

            for stmt in body:
                # Handle assignments
                if isinstance(stmt, HirAssignment):
                    if _is_hollerith_assignment_candidate(stmt, global_symbols, local_symbols):
                        _transform_assignment(stmt, global_symbols)
                        transformed += 1
                # Walk expressions embedded in statements (e.g., IF conditions)
                for attr in ('condition', 'start', 'end', 'step',
                             'while_condition', 'computed_expr',
                             'expression', 'low', 'high',
                             'target_substr_lo', 'target_substr_hi',
                             'file_expr'):
                    child_expr = getattr(stmt, attr, None)
                    if isinstance(child_expr, HirExpr):
                        transformed += _walk_expr(child_expr, global_symbols, local_symbols)
                # Walk expression lists (I/O lists, etc.)
                for attr in ('io_list',):
                    expr_list = getattr(stmt, attr, None)
                    if isinstance(expr_list, list):
                        for child_expr in expr_list:
                            if isinstance(child_expr, HirExpr):
                                transformed += _walk_expr(child_expr, global_symbols, local_symbols)
                # Walk nested bodies (IF blocks, DO loops, etc.)
                for attr in ('then_body', 'else_body', 'body'):
                    children = getattr(stmt, attr, None)
                    if isinstance(children, list):
                        _walk_body(children, local_symbols)

        for hu in hir_units:
            _walk_body(hu.body)
            # Walk contained subprograms
            for contained in getattr(hu, 'contains', []):
                _walk_body(contained.body)

        if transformed:
            dc.note("N005", f"Transformed {transformed} CHARACTER→Hollerith assignment(s)/expr(s)")

        return PassResult.success(input_data, diagnostics=dc)
