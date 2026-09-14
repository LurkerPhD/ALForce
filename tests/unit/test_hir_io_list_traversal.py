"""A call the compiler meets only inside an I/O statement must still be walked
— by the argument counter AND by the ABI classifier.

Round-20 audit, group C finding 2, reproduced end to end in this session.

``HirIoStmt`` carries its ``io_list`` items and its ``fmt_expr`` as real HIR
expressions, so a call there is a call like any other.  Neither of the two
walks that decide the calling convention ever looks at them:

  * ``src/hir/call_counts._scan`` — whose per-callee slot maximum sizes the
    fallback declaration of an undefined callee (ForwardDeclPass) and pads a
    defined callee's signature (CallArgCountPass);
  * ``CallABIClassifierPass._classify_stmt`` — which decides whether a
    CHARACTER actual gets its hidden length slot.

Measured, minimal deck (``PRINT *, FF(C)`` vs ``X = FF(C)``, C a
``CHARACTER*4``, ``FF`` undefined):

    X = FF(C)              →  f2c_r4 F2C_ABI_PROC(ff)(void*, void*);
                              ..._PROC(ff)(f2c_arg(c), reinterpret_cast<void*>(4))
    PRINT *, FF(C)         →  f2c_r4 F2C_ABI_PROC(ff)(void*);
                              ..._PROC(ff)(f2c_arg(c))

and the two together do not compile:

    error: too many arguments to function 'f2c_r4 ff_(void*)'

There are two failure modes, and the second is the dangerous one.  When the
I/O-list site is the *only* site, the maximum shrinks to match it and the
build SUCCEEDS: the callee then reads a string length from a slot the caller
never pushed.  A missing slot is silent — a build failure is the lucky case.

Both walks must therefore cover the whole statement, and to stop this from
recurring they share one authority (``hir_utils.HIR_EXPR_CHILD_ATTRS`` /
``HIR_EXPR_ITEM_ATTRS``) rather than each keeping a private copy that the
next fix can update in one place only — which is exactly how this defect
survived round 20's earlier fix to the sibling walker.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.cpp_ir.cpp_types import CppStringType  # noqa: E402
from src.hir.call_counts import collect_call_arg_counts  # noqa: E402
from src.hir.nodes import (  # noqa: E402
    HirArrayRef, HirAssignment, HirBinaryOp, HirCallArg, HirFunctionCall,
    HirIoStmt, HirLiteral, HirSymbol, HirUnit, HirUnitKind, HirVariable,
)
from src.passes.call_abi_classifier import CallABIClassifierPass  # noqa: E402
from src.symbol_table import ScopedSymbolTable  # noqa: E402

# ``FF`` is undefined (an external routine): the caller has no interface, so
# each CHARACTER actual carries its hidden length slot by position.
CHAR_LEN = 4


def _char_actual(classified: bool = False) -> HirCallArg:
    """A CHARACTER actual.  *classified* stamps the ABI class and hidden
    length ``CallABIClassifierPass`` writes — the counter reads those
    (``arg_abi`` is the single authority for how a call passes each
    argument) rather than re-deriving character-ness from the symbol."""
    a = HirCallArg(expr=HirVariable(name="c"))
    if classified:
        a.arg_abi = "char_star"
        a.char_len = CHAR_LEN
    return a


def _undefined_call(*args: HirCallArg) -> HirFunctionCall:
    return HirFunctionCall(name="ff", args=list(args))


def _symbols() -> ScopedSymbolTable:
    gs = ScopedSymbolTable()
    gs.enter_scope("p")
    gs.set_current_unit("p")
    gs.declare_current("c", HirSymbol(
        name="c", cpp_name="c", cpp_type=CppStringType(length=CHAR_LEN)))
    return gs


def _unit(body) -> HirUnit:
    return HirUnit(kind=HirUnitKind.PROGRAM, name="p", body=list(body))


# ── the counter: per-callee slot maximums ────────────────────────────────

def test_io_list_call_is_counted():
    """``PRINT *, FF(C)`` reserves FF's visible slot and its hidden length."""
    hu = _unit([HirIoStmt(
        io_type="PRINT", io_list=[_undefined_call(_char_actual(classified=True))])])
    totals, visibles, hiddens = collect_call_arg_counts([hu], _symbols())
    assert visibles.get("ff") == 1, (
        f"the PRINT list's call was not visited; visibles={visibles}")
    assert hiddens.get("ff") == 1, (
        f"the hidden CHARACTER length slot was not counted; hiddens={hiddens}")
    assert totals.get("ff") == 2, (
        f"expected 2 ABI slots for ff, got {totals.get('ff')}")


def test_fmt_expr_call_is_counted():
    """``WRITE(u, FMT(C))`` — the format specifier is a real expression."""
    hu = _unit([HirIoStmt(io_type="WRITE",
                          fmt_expr=_undefined_call(_char_actual(classified=True)))])
    totals, visibles, hiddens = collect_call_arg_counts([hu], _symbols())
    assert totals.get("ff") == 2, (
        f"a call in fmt_expr was not counted; totals={totals}")


def test_an_io_list_call_and_an_assignment_call_agree():
    """The defect's signature: the same call counted in one context, missed
    in the other, so the declaration and one of the call sites disagree."""
    a = _char_actual(classified=True)
    hu = _unit([
        # X = FF(C)
        HirFunctionCall(name="ff", args=[a]),
        HirIoStmt(io_type="PRINT",
                  io_list=[_undefined_call(_char_actual(classified=True))]),
    ])
    totals, _, _ = collect_call_arg_counts([hu], _symbols())
    # Without the I/O-list walk only the first site counts; the two contexts
    # must not disagree about the same callee.
    assert totals.get("ff") == 2, (
        "the two call contexts disagree about ff's slot count "
        f"(got {totals.get('ff')}, expected 2)")


# ── the classifier: hidden length slots ──────────────────────────────────

def _classify(stmt, gs: ScopedSymbolTable) -> None:
    CallABIClassifierPass()._classify_stmt(
        stmt, gs, set(), set(), "p", {}, {}, {}, None, frozenset())


def test_io_list_call_args_are_classified():
    """A CHARACTER actual in an I/O list needs the same ABI class it gets
    anywhere else — ``char_star``, which is what emits the hidden length."""
    gs = _symbols()
    call = _undefined_call(_char_actual())
    _classify(HirIoStmt(io_type="PRINT", io_list=[call]), gs)
    assert call.args[0].arg_abi == "char_star", (
        f"io_list argument left unclassified (arg_abi={call.args[0].arg_abi!r}); "
        "the call site then emits no hidden length for it")


def test_fmt_expr_call_args_are_classified():
    gs = _symbols()
    call = _undefined_call(_char_actual())
    _classify(HirIoStmt(io_type="WRITE", fmt_expr=call), gs)
    assert call.args[0].arg_abi == "char_star", (
        f"fmt_expr argument left unclassified (arg_abi={call.args[0].arg_abi!r})")


# ── guard: the contexts that already worked must keep working ────────────

def test_existing_contexts_are_unaffected():
    """Assignment RHS, subscript and operator operand: the shapes the shared
    attribute list already covered must keep working."""
    gs = _symbols()
    # X = FF(C)
    assign_value = _undefined_call(_char_actual())
    _classify(HirAssignment(target=HirVariable(name="x"), value=assign_value), gs)
    assert assign_value.args[0].arg_abi == "char_star", "assignment RHS regressed"
    # A(FF(C))
    subscript = _undefined_call(_char_actual())
    _classify(HirArrayRef(name="a", indices=[subscript]), gs)
    assert subscript.args[0].arg_abi == "char_star", "array subscript regressed"
    # FF(C) + 1
    operand = _undefined_call(_char_actual())
    _classify(HirBinaryOp(op="+", left=operand, right=HirLiteral(value="1")), gs)
    assert operand.args[0].arg_abi == "char_star", "operator operand regressed"
