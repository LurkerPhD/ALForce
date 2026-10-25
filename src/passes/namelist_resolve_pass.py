"""Resolve NAMELIST group references in I/O statements.

Collects NAMELIST declarations and attaches the member variable list to
READ/WRITE statements that reference the group by name.
"""

from __future__ import annotations
from typing import Dict, List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import (HirDeclaration, HirIoStmt, HirSymbol,
                            HirUnitKind, HirUseStmt)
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
    produces: Set[str] = {"namelist_group_modules"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        # A NAMELIST group is an entity of the scoping unit that declares it,
        # so a group declared in a MODULE is visible to every unit that
        # USE-associates the module (F2018 8.6.1 — a namelist group is in the
        # module's export set).  The per-unit table below cannot answer that:
        # it starts empty in each unit, so a READ in a USE-ing program found
        # no group and attached no objects (measured: gap_dg_namelist_52).
        #
        # The module→group table is the relational, cross-unit structure
        # AGENTS.md §0's single-source rule allows in ``ctx``: it is produced
        # here (the one traversal that reads NAMELIST declarations) and read
        # by the per-unit resolution, never re-derived.
        group_modules: Dict[str, Dict[str, List[str]]] = {}
        for hu in ctx.hir_units:
            # A SUBMODULE opens a module-like scope and may declare a
            # NAMELIST group its own module procedures read; the group is
            # keyed by the scope's name like a module's.
            if not hu.is_module_scope:
                continue
            module_groups: Dict[str, List[str]] = {}
            self._collect_groups(hu.body, module_groups)
            for child in hu.contains:
                self._collect_groups(child.body, module_groups)
            if module_groups:
                group_modules[(hu.name or "").lower()] = module_groups
        ctx.namelist_group_modules = group_modules

        for hu in ctx.hir_units:
            nml_groups: Dict[str, List[str]] = {}
            self._collect_groups(hu.body, nml_groups)
            for child in hu.contains:
                self._collect_groups(child.body, nml_groups)
            # The groups this unit USE-associates, from the module table
            # above.  A name the unit declares ITSELF wins (the same
            # shadowing Fortran's name resolution applies), so the imported
            # set only fills in what the unit does not already have.
            for use in self._unit_uses(hu):
                imported = group_modules.get(use)
                if not imported:
                    continue
                for gname, members in imported.items():
                    nml_groups.setdefault(gname, list(members))

            self._resolve_groups(hu.body, nml_groups)
            for child in hu.contains:
                self._resolve_groups(child.body, nml_groups)

        return PassResult.success(input_data)

    def _unit_uses(self, hu: object) -> List[str]:
        """The module names *hu* and its CONTAINS children USE-associate."""
        out: List[str] = []
        body = list(getattr(hu, 'body', []) or [])
        for child in getattr(hu, 'contains', []) or []:
            body.extend(list(getattr(child, 'body', []) or []))
        for stmt in body:
            if isinstance(stmt, HirUseStmt) and stmt.module_name:
                name = stmt.module_name.lower()
                if name not in out:
                    out.append(name)
        return out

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
            # A NAMELIST-directed output statement spells the group where the
            # FORMAT goes — ``PRINT nml`` (F2018 12.6.1) and ``TYPE nml``
            # (12.6.2) — rather than through ``NML=``.  The group name is
            # therefore sitting in ``fmt``, and without this the lowering
            # emitted the group name as a VARIABLE reference (``f2c::write(6,
            # nmlist)``, "'nmlist' was not declared in this scope").  Asked
            # of the same table as ``NML=``, so the two spellings cannot
            # resolve to different members.
            elif (isinstance(stmt, HirIoStmt) and not stmt.nml_group
                  and stmt.io_type.upper() in ("WRITE", "PRINT", "TYPE")):
                _fmt_name = (getattr(stmt, 'fmt', '') or '').strip().lower()
                if (_fmt_name and not stmt.fmt_label
                        and not stmt.fmt_expr
                        and _fmt_name in nml_groups):
                    stmt.nml_group = _fmt_name
                    stmt.namelist_vars = list(nml_groups[_fmt_name])
            for attr in _STMT_BODY_ATTRS:
                nested = getattr(stmt, attr, None)
                if isinstance(nested, list):
                    self._resolve_groups(nested, nml_groups)
