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
  - ``ctx.stmt_func_names`` contains the set of statement function names
  - Each statement function name is registered as a symbol with
    ``is_stmt_func=True`` and ``stmt_func_params`` (audit finding #3), so the
    function's category and dummy-argument list are queryable from the symbol
    table instead of only a sidecar set.
"""

from __future__ import annotations
from typing import Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirAssignment, HirArrayRef, HirVariable, HirSymbol


class StatementFunctionPass(Pass):
    """Detect Fortran statement functions and mark them on HirAssignment nodes.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (side effect: HirAssignment.is_stmt_func, ctx.stmt_func_names,
    plus statement-function symbols registered in the unit scope)
    """

    name = "stmt-func-detect"
    description = "Detect Fortran statement function definitions in HIR"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = {"stmt_func_names", "hir_units", "global_symbols"}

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
            gs.set_current_unit(hu.name.lower() if hu.name else None)
            # Scan body for statement function assignments
            for s in hu.body:
                if not isinstance(s, HirAssignment):
                    continue
                if not isinstance(s.target, HirArrayRef):
                    continue

                name = s.target.name.lower()
                if not name:
                    continue

                # Rule 1: Not a known array variable
                sym = gs.get(name)
                if sym is not None and getattr(sym, 'is_array', False):
                    continue

                # Rule 2: All indices are simple identifiers (dummy args)
                all_idents = True
                for idx in s.target.indices:
                    if not isinstance(idx, HirVariable):
                        all_idents = False
                        break

                if all_idents and s.target.indices:
                    s.is_stmt_func = True
                    stmt_func_names.add(name)
                    # ── Symbolize (audit finding #3): mark the statement
                    #    function's category + dummy-arg names on its symbol.
                    # A statement function is LOCAL to its defining program
                    # unit (Fortran standard): the role must live on the
                    # unit-scope symbol only.  Never stamp it onto a
                    # global-scope symbol — a same-named EXTERNAL/ENTRY/
                    # procedure in another unit (e.g. an ENTRY RSHIFT vs a
                    # local `RSHIFT(K,J)=...` statement function) would then
                    # be mis-classified as a statement function in every
                    # unit, lowering its calls as bare `rshift(...)` lambdas
                    # that do not exist there (BUILD_FAIL).
                    dummy_names = [i.name.lower() for i in s.target.indices
                                   if isinstance(i, HirVariable) and i.name]
                    _sym = gs.lookup_current(name)
                    if _sym is None:
                        _sym = HirSymbol(name=name, cpp_name=name,
                                         is_stmt_func=True,
                                         stmt_func_params=dummy_names)
                        gs.declare_current(name, _sym)
                    else:
                        _sym.is_stmt_func = True
                        _sym.stmt_func_params = dummy_names

        # Store in context for lowering to use
        gs.set_current_unit(None)
        ctx.stmt_func_names = stmt_func_names

        return PassResult.success(input_data)
