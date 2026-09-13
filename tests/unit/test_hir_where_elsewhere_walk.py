"""A call inside an ELSEWHERE branch must be classified and counted like any
other call.

Round-21 audit, finding H-2 (🔴), reproduced end to end in this session.

``HirWhere`` has TWO body fields — ``body`` and ``elsewhere`` (a list of
``HirElsewhere``, each carrying its own ``body``) — and the two walks that
decide the calling convention each spelled out a private field list that had
``body`` but not ``elsewhere``.  A call in the ELSEWHERE branch was therefore
neither ABI-classified nor counted, while the enclosing WHERE body was:

    WHERE (a > 1.0)
       a = 0.0
    ELSEWHERE
       a = FF(C, I)          ! C is CHARACTER*4, FF undefined
    END WHERE

emitted, before the fix:

    f2c_r4 F2C_ABI_PROC(ff)(f2c_arg(c), f2c_arg(i));

— no hidden CHARACTER length slot, and no declaration for ``ff`` at all (the
count was zero, so the fallback forward declaration was never emitted).

This is the ''silence'' failure mode: the count and the classifier shared the
same gap, so they agreed with each other on a wrong convention instead of
disagreeing loudly.  Both now read ``CONSTRUCT_BODY_ATTRS``, the shared
authority — the same repair shape as the round-20 C-2 fix, whose own guard
could not catch this (it checked expression attributes, not body attributes).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.cpp_ir.cpp_types import CppStringType  # noqa: E402
from src.hir.call_counts import collect_call_arg_counts  # noqa: E402
from src.hir.nodes import (  # noqa: E402
    HirCallArg, HirElsewhere, HirForall, HirFunctionCall, HirSelectCase,
    HirCase, HirSymbol, HirUnit, HirUnitKind, HirVariable, HirWhere,
)
from src.passes.call_abi_classifier import CallABIClassifierPass  # noqa: E402
from src.symbol_table import ScopedSymbolTable  # noqa: E402

CHAR_LEN = 4


def _char_actual(classified: bool = False) -> HirCallArg:
    a = HirCallArg(expr=HirVariable(name="c"))
    if classified:
        a.arg_abi = "char_star"
        a.char_len = CHAR_LEN
    return a


def _call(classified: bool = False) -> HirFunctionCall:
    """A call to the undefined ``ff``.  The counter reads the ABI class the
    classifier stamps (``arg_abi`` is the single authority for how a call
    passes each argument), so the counting tests pass *classified=True* — the
    state the real pipeline is in when CallArgCountPass runs."""
    return HirFunctionCall(name="ff", args=[_char_actual(classified)])


def _symbols() -> ScopedSymbolTable:
    gs = ScopedSymbolTable()
    gs.enter_scope("p")
    gs.set_current_unit("p")
    gs.declare_current("c", HirSymbol(
        name="c", cpp_name="c", cpp_type=CppStringType(length=CHAR_LEN)))
    return gs


def _unit(body) -> HirUnit:
    return HirUnit(kind=HirUnitKind.PROGRAM, name="p", body=list(body))


def _where(**kw) -> HirWhere:
    return HirWhere(mask=None, **kw)


# ── the counter ──────────────────────────────────────────────────────────

def test_call_in_elsewhere_body_is_counted():
    hu = _unit([_where(body=[], elsewhere=[HirElsewhere(body=[_call(True)])])])
    totals, visibles, hiddens = collect_call_arg_counts([hu], _symbols())
    assert visibles.get("ff") == 1, (
        f"the ELSEWHERE call was not visited; visibles={visibles}")
    assert hiddens.get("ff") == 1, (
        f"the hidden CHARACTER length slot was not counted; hiddens={hiddens}")


def test_call_in_where_body_is_counted():
    """The branch that already worked must keep working."""
    hu = _unit([_where(body=[_call(True)])])
    totals, _, hiddens = collect_call_arg_counts([hu], _symbols())
    assert totals.get("ff") == 2 and hiddens.get("ff") == 1


def test_where_body_and_elsewhere_agree_on_the_slot_count():
    """The defect's signature: two branches of the same construct disagree."""
    hu = _unit([_where(body=[_call(True)],
                       elsewhere=[HirElsewhere(body=[_call(True)])])])
    totals, _, _ = collect_call_arg_counts([hu], _symbols())
    assert totals.get("ff") == 2, (
        "WHERE body and ELSEWHERE disagree about ff's ABI slot count "
        f"(got {totals.get('ff')}, expected 2)")


def test_call_in_select_case_default_body_is_counted():
    """SELECT CASE's default block is the sibling gap (H-6 reported the same
    shape in the other walkers)."""
    hu = _unit([HirSelectCase(expression=None, cases=[HirCase(body=[_call(True)])],
                              default_body=[])])
    totals, _, _ = collect_call_arg_counts([hu], _symbols())
    assert totals.get("ff") == 2, f"SELECT CASE branch missed; totals={totals}"


def test_call_in_forall_body_is_counted():
    hu = _unit([HirForall(indices=[], mask=None, body=[_call(True)])])
    totals, _, _ = collect_call_arg_counts([hu], _symbols())
    assert totals.get("ff") == 2, f"FORALL body missed; totals={totals}"


# ── the classifier ───────────────────────────────────────────────────────

def _classify(stmt, gs: ScopedSymbolTable) -> None:
    CallABIClassifierPass()._classify_stmt(
        stmt, gs, set(), set(), "p", {}, {}, {}, None, frozenset())


def test_elsewhere_call_args_are_classified():
    gs = _symbols()
    call = _call()
    _classify(_where(body=[], elsewhere=[HirElsewhere(body=[call])]), gs)
    assert call.args[0].arg_abi == "char_star", (
        f"ELSEWHERE argument left unclassified (arg_abi={call.args[0].arg_abi!r}); "
        "the call site then emits no hidden length for it")


def test_where_body_call_args_still_classified():
    gs = _symbols()
    call = _call()
    _classify(_where(body=[call]), gs)
    assert call.args[0].arg_abi == "char_star"


def test_select_case_default_call_args_are_classified():
    gs = _symbols()
    call = _call()
    _classify(HirSelectCase(expression=None, cases=[],
                            default_body=[call]), gs)
    assert call.args[0].arg_abi == "char_star", (
        "SELECT CASE default-branch argument left unclassified")
