"""
Statement function detection pass.

Fortran statement functions are one-line definitions like::

    F(X, Y) = X + Y * 2

They look like array assignments but are actually local function definitions.
This pass detects them BEFORE lowering so the lowering code can mechanically
emit lambdas without doing semantic analysis.

Detection rules for statement functions:
  1. Target must be an ArrayRef (not a plain variable)
  2. Target name must NOT be a known array (not in global_symbols as is_array)
  3. All indices must be simple Identifiers (the dummy arguments)

Note: A statement function's return type may be declared (e.g. ``real*8 f``
before ``f(x) = ...``), so we do NOT require the name to be undeclared.

After this pass:
  - Affected HirAssignment nodes have ``is_stmt_func = True``
  - Each statement function name is registered as a symbol with
    ``is_stmt_func=True`` and ``stmt_func_params`` (audit finding #3), so the
    function's category and dummy-argument list are queryable from the symbol
    table (no separate collection during lowering).
"""

from __future__ import annotations
from typing import Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import (HirAssignment, HirArrayRef, HirVariable, HirSymbol,
                            HirStmt)
from src.symbol_table import ScopedSymbolTable


class StatementFunctionPass(Pass):
    """Detect Fortran statement functions and mark them on HirAssignment nodes.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (side effect: HirAssignment.is_stmt_func, symbol is_stmt_func,
    plus statement-function symbols registered in the unit scope)
    """

    name = "stmt-func-detect"
    description = "Detect Fortran statement function definitions in HIR"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = {"hir_units", "global_symbols"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        h_units = ctx.hir_units or []
        gs = ctx.global_symbols

        stmt_func_names: Set[str] = set()

        for hu in h_units:
            # Resolve "is this name an array?" against THIS unit's own scope:
            # array-ness may only exist on the unit-scope symbol (e.g. a COMMON
            # member whose DIMENSION is declared separately in this unit, or a
            # purely local array), while the merged global symbol carries no
            # such flag.  Innermost-first lookup makes the unit declaration
            # authoritative, exactly as CommonLayoutPass resolves members.
            gs.set_current_unit(hu.name.lower() if hu.name else None,
                                file_id=hu.file_id or "")
            # Scan body for statement function assignments
            for s in hu.body:
                if not self._is_stmt_func_assignment(s, gs):
                    continue
                name = s.target.name.lower()
                if not name:
                    continue
                s.is_stmt_func = True
                stmt_func_names.add(name)
                self._symbolize_stmt_func(s, name, gs)

        gs.set_current_unit(None)
        return PassResult.success(input_data)

    def _is_stmt_func_assignment(self, s: HirStmt,
                                 gs: ScopedSymbolTable) -> bool:
        """True when an assignment is a statement-function definition.

        Narrowed to ``HirArrayRef`` here (not just tested) so the caller can
        read ``.indices`` off ``s.target`` without re-checking.
        """
        if not isinstance(s, HirAssignment):
            return False
        target = s.target
        if not isinstance(target, HirArrayRef):
            return False
        name = target.name.lower()
        if not name:
            return False
        # Rule 1: not a known array variable.
        sym = gs.get(name)
        if sym is not None and getattr(sym, 'is_array', False):
            return False
        # Rule 2: all indices are simple identifiers (dummy args).
        if not target.indices:
            return False
        return all(isinstance(idx, HirVariable) for idx in target.indices)

    def _symbolize_stmt_func(self, s: HirAssignment, name: str, gs: ScopedSymbolTable) -> None:
        """Mark a statement function's role + dummy args on its unit symbol.

        A statement function is LOCAL to its defining program unit: the role
        must live on the unit-scope symbol only.  Never stamp it onto a
        global-scope symbol — a same-named EXTERNAL/ENTRY/procedure in
        another unit would then be mis-classified everywhere (BUILD_FAIL).
        """
        # Only ever called on an assignment _is_stmt_func_assignment
        # accepted, so the target is an HirArrayRef; the guard keeps that
        # precondition explicit (and the read well-typed) rather than
        # assuming it.
        target = s.target
        if not isinstance(target, HirArrayRef):
            return
        dummy_names = [i.name.lower() for i in target.indices
                       if isinstance(i, HirVariable) and i.name]
        _sym = gs.lookup_current(name)
        if _sym is None:
            _sym = HirSymbol(name=name, cpp_name=name, is_stmt_func=True,
                             stmt_func_params=dummy_names)
            gs.declare_current(name, _sym)
        else:
            _sym.is_stmt_func = True
            _sym.stmt_func_params = dummy_names
