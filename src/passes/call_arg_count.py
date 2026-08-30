"""
CallArgCountPass — Count max ABI argument slots per callee at all call sites.

Populates ``ctx.call_arg_counts`` with ``{callee_lower: max_slots}`` where
max_slots counts the ABI slots a call site actually emits — visible actuals
PLUS hidden CHARACTER length slots (char_star / char_star_null / char array
with element length).  Used to pad function definitions with extra void*
params so a callee signature can accept every call site's argument list
(implicit-interface surplus actuals are legal Fortran and are ignored by
the callee, but the C++ signature must still receive them).

The two companion tables split the maxima so the padding can TYPE each
surplus slot correctly: a surplus visible actual becomes a ``void*``
parameter, a surplus hidden CHARACTER length becomes a ``f2c_len``
parameter (conflating them breaks the C++ build — see
``src.hir.call_counts`` docstring).  ``max_total`` is not recoverable as
``max_visible + max_hidden`` (the two may come from different call sites),
so all three are carried.

The hidden-length classification is written onto ``HirCallArg`` by
CallABIClassifierPass, so this pass must run after it.  The count itself is
delegated to ``src.hir.call_counts.collect_call_arg_counts`` — the single
shared traversal also used by ForwardDeclPass (AGENTS.md rule #8); counting
here must NOT re-derive the ABI class from the symbol table.
"""

from __future__ import annotations
from typing import Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.call_counts import collect_call_arg_counts


class CallArgCountPass(Pass):
    """Count max ABI arg slots per callee for void* / f2c_len padding."""

    name = "call-arg-count"
    description = "Count max ABI arg slots per callee for void* / f2c_len padding"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"call_arg_counts", "call_arg_visible_counts",
                          "call_arg_hidden_counts"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        totals, visibles, hiddens = collect_call_arg_counts(ctx.hir_units)
        ctx.call_arg_counts = totals
        ctx.call_arg_visible_counts = visibles
        ctx.call_arg_hidden_counts = hiddens
        return PassResult.success(input_data)
