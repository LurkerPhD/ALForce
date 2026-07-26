"""
CharToHollerithPass — detect CHARACTER literal → INTEGER assignment.

In Fortran, assigning a character literal to an integer variable is a
Hollerith-style assignment: the character bytes are packed into the
integer variable's storage.  For example::

    INTEGER NM1
    NM1 = 'RBE1'   ! pack "RBE1" into the integer

This pass detects such assignments in the HIR and converts the
CHARACTER literal to a HOLLERITH literal so the downstream lowering
produces ``f2c::hollerith<f2c_integer>("RBE1")``.

Must run after ``DeclResolutionPass`` — all ``HirSymbol.cpp_type``
must be fully resolved.  Runs before ``LowerToCppIRPass``.
"""

from __future__ import annotations
from typing import Any

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import (
    HirUnit, HirAssignment, HirLiteral, HirVariable, HirExpr,
)
from src.cpp_ir.cpp_types import CppFundamentalType


# ── Helper ─────────────────────────────────────────────────────────

def _is_integer_fundamental(cpp_type: Any) -> bool:
    """Check if a CppType is a fundamental integer type."""
    if not isinstance(cpp_type, CppFundamentalType):
        return False
    name = cpp_type.name or ""
    # f2c_integer, f2c_i1, f2c_i2, f2c_i4, f2c_i8
    return name in ("f2c_integer",) or name.startswith("f2c_i")


def _is_hollerith_candidate(assignment: HirAssignment,
                            global_symbols: dict) -> bool:
    """Check if this assignment is a CHARACTER→INTEGER Hollerith candidate.

    Returns True when:
      - target is a HirVariable with an integer cpp_type
      - value is a HirLiteral with lit_type == "CHARACTER"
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

    # Check target symbol: must be an integer type
    raw_name = target.name.lower()
    sym = global_symbols.get(raw_name)
    if sym is None:
        return False
    if not _is_integer_fundamental(sym.cpp_type):
        return False

    return True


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


def _transform_assignment(assignment: HirAssignment, global_symbols: dict) -> None:
    """Transform a CHARACTER→INTEGER assignment in-place.

    Changes the value ``HirLiteral.lit_type`` from ``"CHARACTER"`` to
    ``"HOLLERITH"`` and reformats the value to ``NHRBE1`` format so the
    downstream lowering produces ``f2c::hollerith<f2c_integer>(...)``.
    """
    value = assignment.value
    if not isinstance(value, HirLiteral):
        return

    value.lit_type = "HOLLERITH"
    value.value = _char_value_to_hollerith(value)


# ── Pass ──────────────────────────────────────────────────────────

class CharToHollerithPass(Pass):
    """Detect CHARACTER→INTEGER assignments and convert to Hollerith constants.

    In Fortran::

        INTEGER nm1
        nm1 = 'RBE1'   ! Hollerith: pack "RBE1" into integer storage

    After this pass, the HIR literal is tagged ``HOLLERITH`` and the
    lowering ``_lower_literal`` produces ``f2c::hollerith<f2c_integer>("RBE1")``.
    """

    name = "char-to-hollerith"
    description = (
        "Detect CHARACTER literal → INTEGER assignment "
        "and convert to HOLLERITH representation"
    )
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = set()
    preserves: Set[str] = set()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        """Walk HIR units and transform CHARACTER→INTEGER assignments."""
        hir_units: list = ctx.hir_units
        global_symbols = ctx.global_symbols

        if not hir_units:
            return PassResult.success(input_data)

        transformed = 0

        def _walk_body(body: list) -> None:
            """Recursively walk a body list, transforming assignments."""
            nonlocal transformed
            for stmt in body:
                if isinstance(stmt, HirAssignment):
                    if _is_hollerith_candidate(stmt, global_symbols):
                        _transform_assignment(stmt, global_symbols)
                        transformed += 1
                # Walk nested bodies (IF blocks, DO loops, etc.)
                for attr in ('then_body', 'else_body', 'body'):
                    children = getattr(stmt, attr, None)
                    if isinstance(children, list):
                        _walk_body(children)

        for hu in hir_units:
            _walk_body(hu.body)
            # Walk contained subprograms
            for contained in getattr(hu, 'contains', []):
                _walk_body(contained.body)

        if transformed:
            print(f"  [char-to-hollerith] {transformed} assignment(s) converted")

        return PassResult.success(input_data)
