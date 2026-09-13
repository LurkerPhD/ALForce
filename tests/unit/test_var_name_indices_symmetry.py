"""Variable names in EVERY subscript position must be collected.

Round-22 audit.  ``hir_utils._HirVarCollector._visit_expr`` visited the
subscripts of ``HirArrayRef`` but not those of ``HirSubstringRef`` or
``HirMemberAccess``, because the branch meant to cover "a node with indices"
was written against a field that no HIR node has:

    elif hasattr(expr, 'base'):        # <-- no node defines `base`
        self._visit_expr(expr.base)    #     so this never ran
        for idx in getattr(expr, 'indices', []):
            self._visit_expr(idx)      #     and this was dead with it

Measured on the collector directly (``include_call_args=False``):

    a%b(IDX)  as an assignment target  -> ['a', 'rhs']      (IDX lost)
    f(IDX2)   as a substring ref       -> ['f', 'rhs']      (IDX2 lost)
    arr(IDX3)                          -> ['arr','idx3','rhs']   (kept)

``collect_hir_var_names`` feeds ``CallABIClassifierPass``'s ``local_var_refs``,
which decides whether a call-shaped name is a local variable or a procedure
being passed as an argument.  End to end the gap is currently MASKED — a
declared variable resolves through the symbol table first, so a real deck
(``a%b(k) = 7`` with k declared) still classifies correctly — which is why
this is latent rather than live.  It is fixed anyway because it is the same
class of defect the round-20/21 work was about, and because the dead branch
carried a STALE FIELD NAME (`base`), the exact thing the new guards forbid.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir.nodes import (  # noqa: E402
    HirArrayRef, HirAssignment, HirMemberAccess, HirSubstringRef, HirVariable,
)
from src.passes.hir_utils import collect_hir_var_names  # noqa: E402


def _names(target) -> set:
    stmt = HirAssignment(target=target, value=HirVariable(name="rhs"))
    return collect_hir_var_names([stmt], include_call_args=False)


def test_member_access_subscript_is_collected():
    mem = HirMemberAccess(member="b", target=HirVariable(name="a"),
                          indices=[HirVariable(name="idx")])
    assert "idx" in _names(mem), (
        "a variable used only as a derived-type array subscript was not "
        f"collected; got {sorted(_names(mem))}")


def test_substring_ref_indices_are_collected():
    sub = HirSubstringRef(name="f", indices=[HirVariable(name="idx2")])
    assert "idx2" in _names(sub), (
        f"substring-ref indices were not collected; got {sorted(_names(sub))}")


def test_array_ref_subscript_still_collected():
    """The control: this always worked and must keep working."""
    arr = HirArrayRef(name="arr", indices=[HirVariable(name="idx3")])
    assert "idx3" in _names(arr)


def test_nested_subscript_is_collected():
    """A variable one level deeper must be reached too."""
    mem = HirMemberAccess(
        member="b", target=HirVariable(name="a"),
        indices=[HirArrayRef(name="arr", indices=[HirVariable(name="deep")])])
    assert "deep" in _names(mem), (
        f"a variable nested inside a subscript was not collected; "
        f"got {sorted(_names(mem))}")
