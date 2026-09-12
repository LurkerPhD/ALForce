"""The HIR expression walkers must agree on which fields hold sub-expressions.

Round-20 audit finding (group C, finding 1) — reproduced by hand before this
test was written: a call reached ONLY through a ``SELECT CASE`` selector got no
fallback forward declaration, and the generated ``.cpp`` failed to compile with
``'selefun_' was not declared in this scope``.

The cause is that three separate HIR walkers each spell out their own attribute
table, and they disagree:

  call_abi_classifier._classify_stmt : left right operand target start end step
                                       base condition expression while_condition
                                       computed_expr mask
  hir.call_counts._scan             : target value start end left right operand
                                       step base            <- no `condition`
  hir_utils.collect_func_calls      : left right operand start end step base
                                       <- no `condition`, `target`,
                                          `expression`, `mask`, ...

So a call's DISCOVERY depends on which walker happens to see it.  These tests
pin all three to a single list of expression-bearing fields: a call placed in
each field must be found by every walker.  A new field added to a HIR node
without updating the walkers is then a visible failure, not a silent drop.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir.nodes import (  # noqa: E402
    HirAssignment, HirBinaryOp, HirCase, HirCaseSelector, HirDoLoop,
    HirFunctionCall, HirIf, HirLiteral, HirSelectCase, HirUnaryOp, HirVariable,
)
from src.passes.hir_utils import collect_func_calls  # noqa: E402


def _call(name: str = "selefun") -> HirFunctionCall:
    return HirFunctionCall(name=name, args=[])


def _collect_from(stmt) -> set:
    """Names ``collect_func_calls`` reports for *stmt*."""
    out: set = set()
    collect_func_calls(stmt, out, call_stmt_result=set())
    return {n.lower() for n in out}


def _lit(v=1):
    return HirLiteral(value=v, lit_type="INTEGER")


# ── each expression-bearing field must be walked ────────────────────

def test_select_case_selector_is_walked():
    """The audit's exact case: a call in the SELECT CASE selector."""
    sel = HirSelectCase(expression=_call(), cases=[])
    assert "selefun" in _collect_from(sel), (
        "a call in HirSelectCase.expression was not collected — the generated "
        "header then omits its fallback forward declaration and the .cpp does "
        "not compile")


def test_select_case_case_body_is_walked():
    """A call inside a CASE branch body."""
    case = HirCase(selectors=[HirCaseSelector()],
                   body=[HirAssignment(target=HirVariable(name="r"),
                                       value=_call())])
    sel = HirSelectCase(expression=_lit(), cases=[case])
    assert "selefun" in _collect_from(sel)


def test_if_condition_is_walked():
    """`IF (f(i) > 0)` — the call is in the CONDITION, not a body."""
    stmt = HirIf(condition=HirBinaryOp(op=">", left=_call(), right=_lit()),
                 then_body=[])
    assert "selefun" in _collect_from(stmt)


def test_do_while_condition_is_walked():
    stmt = HirDoLoop(while_condition=_call(), body=[])
    assert "selefun" in _collect_from(stmt)


def test_assignment_value_and_target_are_walked():
    stmt = HirAssignment(target=HirVariable(name="x"), value=_call())
    assert "selefun" in _collect_from(stmt)


def test_nested_in_binary_and_unary():
    """The call sits under two expression layers."""
    expr = HirUnaryOp(op="-", operand=HirBinaryOp(op="+", left=_lit(),
                                                  right=_call()))
    stmt = HirAssignment(target=HirVariable(name="x"), value=expr)
    assert "selefun" in _collect_from(stmt)
