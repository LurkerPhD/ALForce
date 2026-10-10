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
from typing import Dict, List, Optional, Set, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.symbol_table import ScopedSymbolTable, unit_scope_key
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
        gs = ctx.global_symbols

        for hu in ctx.hir_units:
            gs.set_current_unit(hu.name.lower() if hu.name else None,
                                file_id=hu.file_id or "")
            self._scan_units(hu, result, char_returns, gs)
        gs.set_current_unit(None)

        ctx.assumed_char_params = result
        ctx.assumed_char_returns = char_returns

        # Mark assumed-char return functions on global symbol
        for func_name in char_returns:
            if func_name in gs:
                gs[func_name].is_assumed_char = True

        return PassResult.success(input_data)

    @staticmethod
    def _mark_params(params: List[HirParam], indexes: List[int],
                     gs: ScopedSymbolTable) -> None:
        """Write the flag onto the params of the unit that was just scanned.

        The annotation lands HERE, on the unit whose own body produced these
        indexes, and never through a lookup by name.  ``result`` is keyed by
        bare lowercase name, so a name several units share — LAPACK's ``_64``
        mirrors copy ``TESTING/LIN/alaerh.f`` into ten ``xlintst*_64_sources/``
        directories, ten identical ``SUBROUTINE ALAERH_64`` — collapses to one
        entry, and the write-back that re-found the unit by name annotated
        only the FIRST and stopped.  The other nine kept fixed-length dummies
        while their bodies still referenced the assumed-length slot, so the
        hidden length parameter they were never given fell back to a padding
        placeholder:

            alaerh_64.cpp:73: error: '_f2c_len_subnam_safe' was not declared
            F2C_ABI_PROC(lsamen_64)(..., _f2c_len_subnam_safe, 5)

        144 errors, in exactly 9 of the 10 copies — the shape of that ``break``.
        """
        for idx in indexes:
            if idx < len(params):
                params[idx].is_assumed_char = True
                pname = params[idx].name.lower()
                if pname in gs:
                    gs[pname].is_assumed_char = True

    def _scan_units(self, hu: HirUnit, result: Dict[str, List[int]],
                    char_returns: Set[str], gs: ScopedSymbolTable,
                    host_key: Optional[Tuple[str, str]] = None) -> None:
        """Scan a HirUnit (and its contains) for CHARACTER*(*) params and returns.

        Each unit is scanned in its OWN scope — a CONTAINS child's symbols
        live under the child, not under the host (mirror of
        ArrayResultPass's walk), so a name shared with the host resolves to
        the symbol this unit actually declared.
        """
        gs.set_current_unit(hu.name.lower() if hu.name else None,
                            host_key=host_key, file_id=hu.file_id or "")
        if hu.kind in (HirUnitKind.SUBROUTINE, HirUnitKind.FUNCTION):
            self._scan_unit(hu, result, gs)
            self._scan_entries(hu, result, gs)
            self._scan_return(hu, char_returns, gs)
        for child in hu.contains:
            self._scan_units(child, result, char_returns, gs,
                             host_key=unit_scope_key(hu))

    def _scan_return(self, hu: HirUnit, char_returns: Set[str],
                     gs: ScopedSymbolTable) -> None:
        """Detect a CHARACTER*(*) SCALAR function return.

        The ``return_type`` is the RESULT's element type, so an ARRAY-valued
        result carries an assumed-length element here while its ABI is the
        array result slot, not the hidden string buffer.  Recording it as an
        assumed-char return added a ``_ret_<name>_`` buffer+length parameter
        the array ABI does not have (measured: the callee's slot list was
        shifted by two against a call site that passes the array result), so
        the ARRAY case is excluded by the fact that decides it — the result
        SYMBOL's rank, the same authority ArrayResultPass reads.
        """
        from src.cpp_ir.cpp_types import CppStringType
        if hu.kind != HirUnitKind.FUNCTION:
            return
        if not (isinstance(hu.return_type, CppStringType)
                and hu.return_type.length == -1):
            return
        result_name = (getattr(hu, 'result_name', '') or hu.name or '').lower()
        result_sym = gs.get(result_name)
        if result_sym is not None and result_sym.is_array:
            return
        char_returns.add(hu.name.lower())

    def _scan_unit(self, hu: HirUnit, result: Dict[str, List[int]],
                   gs: ScopedSymbolTable) -> None:
        """Scan a single Subroutine/Function unit for CHARACTER*(*) params."""
        uname = hu.name.lower()
        param_index = self._build_param_index(hu.params)
        if not param_index:
            return
        assumed = self._find_assumed_char_params(hu.body, param_index)
        if assumed:
            result[uname] = sorted(set(assumed))
            self._mark_params(hu.params, assumed, gs)

    def _scan_entries(self, hu: HirUnit, result: Dict[str, List[int]],
                      gs: ScopedSymbolTable) -> None:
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
                self._mark_params(entry.params, eassumed, gs)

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
