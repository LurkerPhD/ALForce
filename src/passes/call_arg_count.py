"""
CallArgCountPass — Count max ABI argument slots per callee at all call sites.

Populates ``ctx.call_arg_counts`` with ``{callee_lower: max_slots}`` where
max_slots counts the ABI slots a call site actually emits — visible actuals
PLUS hidden CHARACTER length slots (char_star / char_star_null / char array
with element length).  Used to pad function definitions with extra void*
params so a callee signature can accept every call site's argument list
(implicit-interface surplus actuals are legal Fortran and are ignored by
the callee, but the C++ signature must still receive them).

The hidden-length classification is written onto ``HirCallArg`` by
CallABIClassifierPass, so this pass must run after it.  The count itself is
delegated to ``src.hir.call_counts.max_call_arg_counts`` — the single shared
traversal also used by ForwardDeclPass (AGENTS.md rule #8); counting here
must NOT re-derive the ABI class from the symbol table.
"""

from __future__ import annotations
from typing import Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.call_counts import max_call_arg_counts


class CallArgCountPass(Pass):
    """Count max ABI arg slots per callee for void* padding."""

    name = "call-arg-count"
    description = "Count max ABI arg slots per callee for void* padding"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"call_arg_counts"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        ctx.call_arg_counts = max_call_arg_counts(ctx.hir_units)
        return PassResult.success(input_data)
