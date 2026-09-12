"""
CharLenPass — Detect CHARACTER*(*) parameters for hidden length arguments.

Populates:
  - ``ctx.assumed_char_params`` — {func_name_lower: [param_index, ...]}
  - ``ctx.assumed_char_returns`` — set of function names with CHARACTER*(*) return
  - ``ctx.global_symbols[name].is_assumed_char = True``
  - ``HirParam.is_assumed_char = True`` on hir_units params

Reads from ``ctx.hir_units`` (typed HIR) — no raw AST dict access.
"""

from __future__ import annotations
from typing import Dict, List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirDeclaration, HirParam, HirStmt,
)


class CharLenPass(Pass):
    """Detect CHARACTER*(*) parameters needing hidden length args."""

    name = "char-len"
    description = "Detect CHARACTER*(*) parameters and function returns needing hidden length args"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "hir_units"}
    produces: Set[str] = {"assumed_char_params", "assumed_char_returns", "global_symbols", "hir_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        result: Dict[str, List[int]] = {}
        char_returns: Set[str] = set()

        for hu in ctx.hir_units:
            self._scan_units(hu, result, char_returns)

        ctx.assumed_char_params = result
        ctx.assumed_char_returns = char_returns

        # ── Write is_assumed_char onto HirSymbol and HirParam nodes ──
        gs = ctx.global_symbols
        h_units = ctx.hir_units or []

        # Mark assumed-char params on HirParam and global symbol.
        # ``_scan_units`` recurses into CONTAINS subprograms, so the assumed
        # set may name a contained unit — the write-back must search those too
        # (a contained subprogram's assumed-length dummy, e.g.
        # ``CHARACTER(LEN=host_dummy) :: word``, would otherwise be collected
        # but never annotated, leaving its ``cpp_type`` cleared by
        # CharLenResolutionPass and the H008 gate failing on every reference).
        def _mark_unit(hu: HirUnit, func_name: str, param_indexes: List[int]) -> bool:
            if hu.name and hu.name.lower() == func_name:
                for idx in param_indexes:
                    if idx < len(hu.params):
                        hu.params[idx].is_assumed_char = True
                        pname = hu.params[idx].name.lower()
                        if pname in gs:
                            gs[pname].is_assumed_char = True
                return True
            # ENTRY points of this unit
            for entry in getattr(hu, 'entries', []):
                if entry.name.lower() == func_name:
                    for idx in param_indexes:
                        if idx < len(entry.params):
                            entry.params[idx].is_assumed_char = True
                            pname = entry.params[idx].name.lower()
                            if pname in gs:
                                gs[pname].is_assumed_char = True
                    return True
            # CONTAINS subprograms
            for child in getattr(hu, 'contains', []):
                if _mark_unit(child, func_name, param_indexes):
                    return True
            return False

        for func_name, param_indexes in result.items():
            for hu in h_units:
                if _mark_unit(hu, func_name, param_indexes):
                    break

        # Mark assumed-char return functions on global symbol
        for func_name in char_returns:
            if func_name in gs:
                gs[func_name].is_assumed_char = True

        return PassResult.success(input_data)

    def _scan_units(self, hu: HirUnit, result: Dict[str, List[int]],
                    char_returns: Set[str]) -> None:
        """Scan a HirUnit (and its contains) for CHARACTER*(*) params and returns."""
        if hu.kind in (HirUnitKind.SUBROUTINE, HirUnitKind.FUNCTION):
            self._scan_unit(hu, result)
            self._scan_entries(hu, result)
            self._scan_return(hu, char_returns)
        for child in hu.contains:
            self._scan_units(child, result, char_returns)

    def _scan_return(self, hu: HirUnit, char_returns: Set[str]) -> None:
        """Detect CHARACTER*(*) function return."""
        from src.cpp_ir.cpp_types import CppStringType
        if hu.kind == HirUnitKind.FUNCTION:
            if isinstance(hu.return_type, CppStringType) and hu.return_type.length == -1:
                char_returns.add(hu.name.lower())

    def _scan_unit(self, hu: HirUnit, result: Dict[str, List[int]]) -> None:
        """Scan a single Subroutine/Function unit for CHARACTER*(*) params."""
        uname = hu.name.lower()
        param_index = self._build_param_index(hu.params)
        if not param_index:
            return
        assumed = self._find_assumed_char_params(hu.body, param_index)
        if assumed:
            result[uname] = sorted(set(assumed))

    def _scan_entries(self, hu: HirUnit, result: Dict[str, List[int]]) -> None:
        """Scan ENTRY points within a unit for CHARACTER*(*) params."""
        for entry in hu.entries:
            ename = entry.name.lower()
            if not ename:
                continue
            eparam_index = self._build_param_index(entry.params)
            if not eparam_index:
                continue
            eassumed = self._find_assumed_char_params(hu.body, eparam_index)
            if eassumed:
                result[ename] = sorted(set(eassumed))

    @staticmethod
    def _build_param_index(params: List[HirParam]) -> Dict[str, int]:
        """Build {param_name_lower: index} map from HirParam list."""
        result: Dict[str, int] = {}
        for pi, hp in enumerate(params):
            if hp.name:
                result[hp.name.lower()] = pi
        return result

    @staticmethod
    def _find_assumed_char_params(body: List[HirStmt],
                                   param_index: Dict[str, int]) -> List[int]:
        """Find CHARACTER*(*) params in a HIR body.

        CHARACTER*(*) is signalled by HirDeclaration.length == -1
        (normalized by AST→HIR conversion).
        """
        assumed: List[int] = []
        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if stmt.var_type.upper() != "CHARACTER":
                continue
            if stmt.length != -1:
                continue
            for sym in stmt.variables:
                pname = sym.name.lower()
                if pname in param_index:
                    assumed.append(param_index[pname])
        return assumed
