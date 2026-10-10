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
from typing import Any, List, Optional, Set

from src.symbol_table import ScopedSymbolTable, unit_scope_key

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.passes.hir_utils import CONSTRUCT_BODY_ATTRS
from src.hir.nodes import (
    HirAssignment, HirLiteral, HirVariable, HirExpr, HirBinaryOp, HirStmt,
)
from src.cpp_ir.cpp_types import (CppFundamentalType,
                                  is_integer_cpp_type, is_float_cpp_type)


# ── Type helpers ──────────────────────────────────────────────────

def _is_numeric_fundamental(cpp_type: Any) -> bool:
    """Check if a CppType is a numeric (integer or float) type.

    Hollerith packing applies to integer/real storage only — logical and
    complex are excluded (they have their own runtime forms).  Uses the
    shared structured predicates (audit round 4 B3: the one-line wrapper
    indirection and the drifted per-pass ``_is_character_type`` copies were
    removed; character-ness now comes from the shared
    ``is_fortran_character_cpp_type`` when needed).
    """
    return is_integer_cpp_type(cpp_type) or is_float_cpp_type(cpp_type)


# ── Assignment check ──────────────────────────────────────────────

def _is_hollerith_assignment_candidate(assignment: HirAssignment,
                                       global_symbols: ScopedSymbolTable) -> bool:
    """Check if this assignment is a CHARACTER→numeric Hollerith candidate.

    Returns True when:
      - target is a HirVariable with a numeric (integer or float) cpp_type
      - value is a HirLiteral with lit_type == "CHARACTER"

    ``global_symbols`` is program-unit scoped, so ``get()`` resolves the
    target against the current unit's own declaration.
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

    # Check target symbol type (current unit scope)
    raw_name = target.name.lower()
    sym = global_symbols.get(raw_name)
    if sym is None:
        return False
    if not _is_numeric_fundamental(sym.cpp_type):
        return False

    return True


# ── Expression check (binary ops) ─────────────────────────────────

def _is_hollerith_expr_candidate(binop: HirBinaryOp,
                                 global_symbols: ScopedSymbolTable) -> bool:
    """Check if a HirBinaryOp has a CHARACTER literal vs numeric variable.

    Returns True when one operand is a HirVariable with numeric type and
    the other is a HirLiteral with CHARACTER type.
    """
    left, right = binop.left, binop.right

    def _var_is_numeric(var: HirVariable) -> bool:
        """Check if a HirVariable has numeric type (current unit scope)."""
        sym = global_symbols.get(var.name.lower())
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
                          global_symbols: ScopedSymbolTable) -> Optional[CppFundamentalType]:
    """Get the numeric target cpp_type from the variable side of a binary op.

    Returns ``None`` when neither operand is a numeric-typed variable — the
    caller only reaches here after ``_is_hollerith_expr_candidate`` returned
    True (which requires exactly that), so the None arm is the unreachable
    guard for a direct call, not a normal outcome.
    """
    left, right = binop.left, binop.right
    for side in (left, right):
        if isinstance(side, HirVariable):
            raw_name = side.name.lower()
            sym = global_symbols.get(raw_name)
            if sym is not None and isinstance(sym.cpp_type, CppFundamentalType) \
                    and _is_numeric_fundamental(sym.cpp_type):
                # ``_is_numeric_fundamental`` tests the integer/float
                # fundamental predicates, so the isinstance above is the
                # shape that predicate already requires.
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


def _transform_assignment(assignment: HirAssignment,
                          global_symbols: ScopedSymbolTable) -> None:
    """Transform a CHARACTER→numeric assignment in-place."""
    value = assignment.value
    if not isinstance(value, HirLiteral):
        return

    # Only a HirVariable target can carry a symbol type; the candidate check
    # that admits this call already rejected every other target form.
    if not isinstance(assignment.target, HirVariable):
        return
    raw_name = assignment.target.name.lower()
    sym = global_symbols.get(raw_name)
    if sym is None:
        return
    if not _is_numeric_fundamental(sym.cpp_type):
        return

    # ``_is_numeric_fundamental`` is true only for the integer/float
    # fundamentals, so the attribute is the fundamental storage type the
    # Hollerith template needs.
    target_type = sym.cpp_type
    if not isinstance(target_type, CppFundamentalType):
        return
    _transform_literal(value, target_type)


# ── Expression walk ───────────────────────────────────────────────

def _walk_expr(expr: Optional[HirExpr],
               global_symbols: ScopedSymbolTable) -> int:
    """Recursively walk an expression, converting CHARACTER literals in
    binary operations that have a numeric operand.

    ``expr`` is Optional because the statement walker forwards every optional
    expression slot (``condition``, ``start``/``end``, ...) and the binary
    operator's own children; a None contributes nothing.

    Returns the number of conversions performed.
    """
    if isinstance(expr, HirBinaryOp):
        if _is_hollerith_expr_candidate(expr, global_symbols):
            target_type = _get_expr_target_type(expr, global_symbols)
            if target_type is not None:
                # Find the CHARACTER literal side and convert it
                left, right = expr.left, expr.right
                for side in (left, right):
                    if isinstance(side, HirLiteral) and \
                       (side.lit_type or "").upper() == "CHARACTER":
                        _transform_literal(side, target_type)
                        return 1
        # Recurse into both sides
        result = 0
        result += _walk_expr(expr.left, global_symbols)
        result += _walk_expr(expr.right, global_symbols)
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

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        """Walk HIR units and transform CHARACTER→numeric assignments/comparisons."""
        dc = DiagnosticCollector()
        hir_units: list = ctx.hir_units
        global_symbols = ctx.global_symbols

        if not hir_units:
            return PassResult.success(input_data, diagnostics=dc)

        transformed = 0

        for hu in hir_units:
            global_symbols.set_current_unit(hu.name.lower(),
                file_id=hu.file_id or "")
            transformed += self._walk_body(hu.body, global_symbols)
            # Walk contained subprograms
            for contained in getattr(hu, 'contains', []):
                global_symbols.set_current_unit(
                    contained.name.lower(), host_key=unit_scope_key(hu),
                    file_id=hu.file_id or "")
                transformed += self._walk_body(contained.body, global_symbols)
        global_symbols.set_current_unit(None)

        if transformed:
            dc.note("N005", f"Transformed {transformed} CHARACTER→Hollerith assignment(s)/expr(s)")

        return PassResult.success(input_data, diagnostics=dc)

    def _walk_body(self, body: List[HirStmt], global_symbols: ScopedSymbolTable) -> int:
        """Transform CHARACTER→Hollerith in one body list; returns count.

        Variable types resolve via the scoped ``global_symbols`` (current
        unit's own declarations), so same-named variables in other units
        never interfere.
        """
        transformed = 0
        for stmt in body:
            # Handle assignments
            if isinstance(stmt, HirAssignment):
                if _is_hollerith_assignment_candidate(stmt, global_symbols):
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
                    transformed += _walk_expr(child_expr, global_symbols)
            # Walk expression lists (I/O lists, etc.)
            for attr in ('io_list',):
                expr_list = getattr(stmt, attr, None)
                if isinstance(expr_list, list):
                    for child_expr in expr_list:
                        if isinstance(child_expr, HirExpr):
                            transformed += _walk_expr(child_expr, global_symbols)
            # Walk nested bodies (IF/ELSE chains, DO/WHERE/FORALL bodies,
            # SELECT CASE branches, ELSEWHERE) through the shared authority —
            # a private list silently skipped SELECT CASE and ELSEWHERE
            # (round-21 audit, H-1).
            for attr in CONSTRUCT_BODY_ATTRS:
                children = getattr(stmt, attr, None)
                if isinstance(children, list):
                    transformed += self._walk_body(children, global_symbols)
        return transformed
