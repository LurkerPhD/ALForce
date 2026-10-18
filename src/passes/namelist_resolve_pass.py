"""Resolve NAMELIST group references in I/O statements.

Collects NAMELIST declarations and attaches the member variable list to
READ/WRITE statements that reference the group by name.
"""

from __future__ import annotations
from typing import Dict, List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirDeclaration, HirIoStmt, HirSymbol
from src.passes.hir_utils import CONSTRUCT_BODY_ATTRS


# Shared authority (round-21 audit, H-6): CASE DEFAULT / ELSEWHERE bodies
# were not searched for NAMELIST declarations.
_STMT_BODY_ATTRS = CONSTRUCT_BODY_ATTRS


class NamelistResolvePass(Pass):
    """Resolve NAMELIST group names to their member variable lists.

    Collects NAMELIST declarations (``namelist /group/ a, b, c``) and
    populates ``namelist_vars`` on I/O statements that reference the group
    (``read(1, group)`` / ``write(1, nml=group)``).

    Runs after HIR is built but before lowering.  Modifies HIR in-place.
    """

    name = "namelist-resolve"
    description = "Resolve NAMELIST group names to variable lists"
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = set()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        for hu in ctx.hir_units:
            nml_groups: Dict[str, List[str]] = {}
            self._collect_groups(hu.body, nml_groups)
            for child in hu.contains:
                self._collect_groups(child.body, nml_groups)

            self._resolve_groups(hu.body, nml_groups)
            for child in hu.contains:
                self._resolve_groups(child.body, nml_groups)

        return PassResult.success(input_data)

    def _collect_groups(self, body: list, result: Dict[str, List[str]]) -> None:
        for stmt in body:
            if isinstance(stmt, HirDeclaration) and stmt.var_type == "NAMELIST":
                group_name = stmt.common_name.lower()
                var_names = [v.name for v in stmt.variables
                             if isinstance(v, HirSymbol)]
                # F2018 9.6.1: successive NAMELIST statements naming one
                # group EXTEND that group — they do not replace it.  Assigning
                # left only the last statement's members, so a second
                # ``namelist /nl/ infinity`` dropped ``foo`` from the group
                # and the READ never assigned it (measured:
                # gap_dg_namelist_43's ``foo(1:6)`` stayed at its initial
                # value).
                result.setdefault(group_name, []).extend(var_names)
            for attr in _STMT_BODY_ATTRS:
                nested = getattr(stmt, attr, None)
                if isinstance(nested, list):
                    self._collect_groups(nested, result)

    def _resolve_groups(self, body: list, nml_groups: Dict[str, List[str]]) -> None:
        for stmt in body:
            if isinstance(stmt, HirIoStmt) and stmt.nml_group:
                group_key = stmt.nml_group.lower()
                if group_key in nml_groups:
                    stmt.namelist_vars = list(nml_groups[group_key])
            for attr in _STMT_BODY_ATTRS:
                nested = getattr(stmt, attr, None)
                if isinstance(nested, list):
                    self._resolve_groups(nested, nml_groups)
