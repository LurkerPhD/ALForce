"""A generic-interface call must be resolved wherever it sits in an expression.

Round-20 audit finding (group C, finding 6).  ``GenericInterfaceResolvePass``
rewrites a call through a generic name (``gen(j)``) to its specific procedure
(``gi``); lowering then emits the specific procedure's module-mangled symbol.

The pass walked only ``stmt`` itself, ``stmt.value`` — and only when the value
WAS the call — and the I/O list.  ``k = gen(j) + 1`` puts the call one level
down, in the assignment's ``left`` subtree, so it was never rewritten and the
generic name reached the emitter verbatim:

    k = gen(j) + 1;        // 'gen' was not declared in this scope

The round-20 fix completed the attribute list in ``hir_utils``'s call SCANNER
but left this REWRITING walker behind, which is why the two halves now share
``HIR_EXPR_CHILD_ATTRS`` / ``HIR_EXPR_ITEM_ATTRS``.

Each test below places one call in a different expression-bearing field.  The
locator (``_first_call``) walks EVERY dataclass field, deliberately NOT the
shared list, so it finds the call wherever it lives — if the pass walks a
narrower set than the shared list, the call is still found and its name is
still ``gen``, and the test fails on the name rather than on a missing call.
"""

from __future__ import annotations

import sys
from dataclasses import fields, is_dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir.nodes import (  # noqa: E402
    HirArrayRef, HirAssignment, HirBinaryOp, HirCallArg, HirDoLoop,
    HirFunctionCall, HirIf, HirInterfaceBlock, HirLiteral, HirParam, HirUnit,
    HirUnitKind, HirUseStmt, HirVariable,
)
from src.passes.generic_interface_resolve import GenericInterfaceResolvePass  # noqa: E402

# The specific procedure's parameter type, and the type of the caller's
# variable ``j`` — they must agree or no signature match is possible.
_I4 = SimpleNamespace(name="f2c_i4")


def _call(name="gen"):
    return HirFunctionCall(name=name, args=[HirCallArg(expr=HirVariable(
        name="j"))])


def _resolve(stmt):
    """Run the pass over *stmt* and return the (possibly rewritten) node.

    The unit models the real shape: the caller USEs a module, and that module
    — which both declares the generic interface and CONTAINS the specific
    procedure — is a module of the conversion.  ``_interface_scope_for``
    narrows ``ctx.interface_map`` to what the caller can actually see, so a
    caller with neither the interface nor the USE in scope resolves nothing.
    """
    gi = HirUnit(kind=HirUnitKind.FUNCTION, name="gi", source_file="t.f90",
                 file_id="t.f90",
                 params=[HirParam(name="j", cpp_type=_I4)],
                 return_type=_I4, body=[])
    gm = HirUnit(kind=HirUnitKind.MODULE, name="gm", source_file="m.f90",
                 file_id="m.f90",
                 body=[HirInterfaceBlock(name="gen", procedures=["gi"])],
                 contains=[gi])
    caller = HirUnit(kind=HirUnitKind.SUBROUTINE, name="s", source_file="t.f90",
                     file_id="t.f90", params=[],
                     body=[HirUseStmt(module_name="gm"), stmt], contains=[])
    ctx = SimpleNamespace(
        interface_map={"gen": ["gi"]},
        hir_units=[gm, caller],
        global_symbols={"j": SimpleNamespace(cpp_type=_I4)},
        int_width=4, real_width=4,
        module_proc_map={"gi": "gm"},
    )
    GenericInterfaceResolvePass().run(ctx, {})
    return caller.body[1]


def _first_call(node):
    """The first HirFunctionCall reachable from *node*.

    Walks every dataclass field — NOT the shared attribute list — so the
    locator keeps finding a call the pass failed to reach; the assertion then
    reports the unrewritten NAME, which names the defect precisely.
    """
    seen = set()
    stack = [node]
    while stack:
        cur = stack.pop()
        if id(cur) in seen:
            continue
        seen.add(id(cur))
        if isinstance(cur, HirFunctionCall):
            return cur
        if cur is None or isinstance(cur, (str, int, float, bool)):
            continue
        if isinstance(cur, (list, tuple)):
            stack.extend(cur)
            continue
        if not is_dataclass(cur):
            continue
        for f in fields(cur):
            stack.append(getattr(cur, f.name, None))
    return None


def _resolved_name(stmt):
    call = _first_call(stmt)
    assert call is not None, "no HirFunctionCall found in the statement at all"
    return call.name.lower()


# ── the audit's exact case: the call is not the whole right-hand side ──

def test_call_nested_in_binary_rhs_is_resolved():
    """``k = gen(j) + 1`` — the call sits in the operand, not the value."""
    stmt = HirAssignment(
        target=HirVariable(name="k"),
        value=HirBinaryOp(op="+", left=_call(), right=HirLiteral(
            value=1, lit_type="INTEGER")))
    assert _resolved_name(_resolve(stmt)) == "gi"


def test_bare_call_rhs_is_resolved():
    """``k = gen(j)`` — the pre-existing working case must keep working."""
    stmt = HirAssignment(target=HirVariable(name="k"), value=_call())
    assert _resolved_name(_resolve(stmt)) == "gi"


def test_call_in_if_condition_is_resolved():
    """``IF (gen(j) > 0)`` — a condition, not a body."""
    stmt = HirIf(condition=HirBinaryOp(
        op=">", left=_call(), right=HirLiteral(value=0, lit_type="INTEGER")),
        then_body=[])
    assert _resolved_name(_resolve(stmt)) == "gi"


def test_call_in_do_while_condition_is_resolved():
    stmt = HirDoLoop(while_condition=_call(), body=[])
    assert _resolved_name(_resolve(stmt)) == "gi"


def test_call_in_array_subscript_is_resolved():
    """``a(gen(j))`` — the call is a SUBSCRIPT (HIR_EXPR_ITEM_ATTRS)."""
    stmt = HirAssignment(
        target=HirVariable(name="k"),
        value=HirArrayRef(name="a", indices=[_call()]))
    assert _resolved_name(_resolve(stmt)) == "gi"


def test_call_inside_a_nested_body_is_resolved():
    """A call in an IF body (recursion through the body-attribute list)."""
    stmt = HirIf(condition=HirLiteral(value=1, lit_type="INTEGER"),
                 then_body=[HirAssignment(target=HirVariable(name="k"),
                                          value=_call())])
    assert _resolved_name(_resolve(stmt)) == "gi"


# ── and the resolution must not fire on a name that is not generic ──

def test_non_generic_name_is_left_alone():
    stmt = HirAssignment(target=HirVariable(name="k"), value=_call("other"))
    assert _resolved_name(_resolve(stmt)) == "other"
