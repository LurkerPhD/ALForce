"""
CallArgCountPass — Count max actual arguments per callee at all CALL sites.

Populates ``ctx.call_arg_counts`` with ``{callee_lower: max_args}``.
Used to pad function definitions with extra void* params.

Reads from ``ctx.hir_units`` (typed HIR) — no raw AST dict access.
"""

from __future__ import annotations
from typing import Dict, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirCall, HirStmt


# Fields on HirStmt subclasses that contain nested body lists to recurse into.
_STMT_BODY_ATTRS = ('then_body', 'else_body', 'body', 'cases', 'else_if_blocks')


class CallArgCountPass(Pass):
    """Count max actual args per callee for void* padding."""

    name = "call-arg-count"
    description = "Count max actual args per callee for void* padding"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"call_arg_counts"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        counts: Dict[str, int] = {}
        h_units = ctx.hir_units

        for hu in h_units:
            self._scan_hir_body(hu.body, counts)
            for child in hu.contains:
                self._scan_hir_body(child.body, counts)

        ctx.call_arg_counts = counts
        return PassResult.success(input_data)

    def _scan_hir_body(self, body: list, result: Dict[str, int]) -> None:
        """Walk HIR statements, counting CALL args per callee."""
        for stmt in body:
            if not isinstance(stmt, HirStmt):
                continue
            # Count CALL arguments
            if isinstance(stmt, HirCall):
                callee = stmt.name.lower()
                nargs = len(stmt.args)
                if callee and (callee not in result or nargs > result[callee]):
                    result[callee] = nargs
            # Recurse into nested bodies (IF, DO, SELECT CASE, etc.)
            for attr in _STMT_BODY_ATTRS:
                nested = getattr(stmt, attr, None)
                if isinstance(nested, list):
                    self._scan_hir_body(nested, result)
