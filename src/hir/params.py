"""Shared HIR-derived PARAMETER-name authority for the pre-lowering gate.

The pre-lowering gate (``HIRPreLoweringValidationPass`` and
``ExprTypeResolutionPass``) runs BEFORE ``SaveParamPass``/``ParamCollectPass``
register PARAMETER symbols in the scoped symbol table, so the only authority
for "which names are this unit's own PARAMETER constants" is the unit's HIR
PARAMETER declarations themselves.  Both gate consumers must read the SAME
traversal — a single helper here, never two re-implementations that can drift.

The PARAMETER predicate matches the other authority readers
(``SaveParamPass``/``ParamCollectPass``: ``var_type == "PARAMETER"`` OR the
PARAMETER attribute on a typed declaration such as ``INTEGER, PARAMETER ::
x``).
"""

from __future__ import annotations
from typing import Dict

from src.hir.nodes import HirDeclaration, HirUnit


def collect_unit_param_decls(hir_units: list[HirUnit]) -> Dict[str, Dict[str, HirDeclaration]]:
    """``{unit_name_lower: {param_name_lower: declaring HirDeclaration}}``.

    Walks each unit and its CONTAINS subprograms (a subprogram sees its own
    PARAMETERs; host-association is handled separately by the consumers).
    """
    result: Dict[str, Dict[str, HirDeclaration]] = {}
    for hu in hir_units or []:
        for scope_hu in ([hu] + list(getattr(hu, 'contains', []))):
            bucket = result.setdefault(scope_hu.name.lower(), {})
            for stmt in scope_hu.body:
                if not isinstance(stmt, HirDeclaration):
                    continue
                if stmt.var_type != "PARAMETER" and \
                        "PARAMETER" not in [a.upper() for a in stmt.attributes]:
                    continue
                for sym in stmt.variables:
                    if sym.name:
                        bucket[sym.name.lower()] = stmt
    return result
