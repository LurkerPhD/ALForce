"""
CallArgCountPass — Count max actual arguments per callee at all CALL sites.

Populates ``ctx.call_arg_counts`` with ``{callee_lower: max_args}``.
Used to pad function definitions with extra void* params.
"""

from __future__ import annotations
from typing import Dict

from src.passes.infrastructure import Pass, PassContext, PassResult


class CallArgCountPass(Pass):
    """Count max actual args per callee for void* padding."""

    name = "call-arg-count"
    description = "Count max actual args per callee for void* padding"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        counts: Dict[str, int] = {}

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                self._scan_unit(unit, counts)

        ctx.call_arg_counts = counts
        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, result: Dict[str, int]):
        body = unit.get("body", [])
        self._scan_body(body, result)
        for child in unit.get("contains", []):
            self._scan_unit(child, result)

    def _scan_body(self, body: list, result: Dict[str, int]):
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") == "Call":
                callee = stmt.get("name", "").lower()
                nargs = len(stmt.get("args", []))
                # Include alternate return labels as extra void* params
                alt_returns = stmt.get("alternate_return_labels", [])
                nargs += len(alt_returns)
                if callee and (callee not in result or nargs > result[callee]):
                    result[callee] = nargs
            # Recurse into nested bodies
            for val in stmt.values():
                if isinstance(val, list):
                    self._scan_body(val, result)
                elif isinstance(val, dict) and "body" in val:
                    blist = val["body"]
                    if isinstance(blist, list):
                        self._scan_body(blist, result)
