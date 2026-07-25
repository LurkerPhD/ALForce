"""
Statement function detection pass.

Fortran statement functions are one-line definitions like::

    F(X, Y) = X + Y * 2

They look like array assignments but are actually local function definitions.
This pass detects them BEFORE lowering so the lowering code can mechanically
emit lambdas without doing semantic analysis.

Detection rules (from old generator _is_stmt_func_def):
  1. Target must be an ArrayRef (not a plain variable)
  2. Target name must NOT be a known array (not in global_symbols as is_array)
  3. Target name must NOT be explicitly declared in the unit body
  4. All indices must be simple Identifiers (the dummy arguments)

After this pass:
  - Affected HirAssignment nodes have ``is_stmt_func = True``
  - ``ctx.stmt_func_names`` contains the set of statement function names
"""

from __future__ import annotations
from typing import Dict, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirAssignment, HirArrayRef, HirVariable, HirDeclaration


class StatementFunctionPass(Pass):
    """Detect Fortran statement functions and mark them on HirAssignment nodes.

    Input:  parse_result dict (reads ctx.hir_units)
    Output: same (side effect: HirAssignment.is_stmt_func, ctx.stmt_func_names)
    """

    name = "stmt-func-detect"
    description = "Detect Fortran statement function definitions in HIR"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        h_units = getattr(ctx, 'hir_units', []) or []
        gs = getattr(ctx, 'global_symbols', {}) or {}

        stmt_func_names: Set[str] = set()

        for hu in h_units:
            # Collect explicitly declared variable names from this unit's body
            declared: Set[str] = set()
            for s in hu.body:
                if isinstance(s, HirDeclaration):
                    for sym in s.variables:
                        declared.add(sym.name.lower())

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

                # Rule 2: Not explicitly declared in this unit
                if name in declared:
                    continue

                # Rule 3: All indices are simple identifiers (dummy args)
                all_idents = True
                for idx in s.target.indices:
                    if not isinstance(idx, HirVariable):
                        all_idents = False
                        break

                if all_idents and s.target.indices:
                    s.is_stmt_func = True
                    stmt_func_names.add(name)

        # Store in context for lowering to use
        ctx.stmt_func_names = stmt_func_names

        return PassResult.success(input_data)
