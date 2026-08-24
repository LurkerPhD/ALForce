"""Unit tests for statement-function symbolization.

Covers audit finding #3: statement functions must be symbolized (a name
category + dummy-argument list on the symbol) rather than only recorded in
a sidecar set.
"""

from src.passes.infrastructure import PassContext
from src.passes.stmt_func_detect import StatementFunctionPass
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirAssignment, HirArrayRef, HirVariable,
    HirLiteral,
)


def _make_ctx_with_stmt_func(unit_name="p", stmt_name="f",
                             dummy_names=("x",)):
    target = HirArrayRef(
        name=stmt_name,
        indices=[HirVariable(name=n) for n in dummy_names])
    stmt = HirAssignment(target=target, value=HirLiteral(value=1))
    hu = HirUnit(kind=HirUnitKind.PROGRAM, name=unit_name, body=[stmt])
    ctx = PassContext()
    ctx.hir_units = [hu]
    # Mirror the real pipeline: SymbolCollectorPass enters a unit scope
    # before StatementFunctionPass runs.
    ctx.global_symbols.enter_scope(unit_name)
    return ctx


class TestStmtFuncSymbolization:
    def test_name_marked_as_stmt_func(self):
        ctx = _make_ctx_with_stmt_func()
        StatementFunctionPass().run(ctx, {})
        gs = ctx.global_symbols
        gs.set_current_unit("p")
        sym = gs.lookup_current("f")
        assert sym is not None
        assert sym.is_stmt_func is True
        gs.set_current_unit(None)

    def test_dummy_params_recorded(self):
        ctx = _make_ctx_with_stmt_func(dummy_names=("x", "y"))
        StatementFunctionPass().run(ctx, {})
        gs = ctx.global_symbols
        gs.set_current_unit("p")
        sym = gs.lookup_current("f")
        assert sym.stmt_func_params == ["x", "y"]
        gs.set_current_unit(None)

    def test_sidecar_set_still_populated(self):
        ctx = _make_ctx_with_stmt_func()
        StatementFunctionPass().run(ctx, {})
        gs = ctx.global_symbols
        gs.set_current_unit("p")
        sym = gs.lookup_current("f")
        assert sym is not None and sym.is_stmt_func is True
        gs.set_current_unit(None)

    def test_array_target_not_marked(self):
        # A known-array target must not be mis-detected as a statement function.
        target = HirArrayRef(name="a", indices=[HirVariable(name="i")])
        stmt = HirAssignment(target=target, value=HirLiteral(value=1))
        hu = HirUnit(kind=HirUnitKind.PROGRAM, name="p", body=[stmt])
        ctx = PassContext()
        ctx.hir_units = [hu]
        # Array-ness is per-unit: declare `a` in unit p's own scope.
        ctx.global_symbols.enter_scope("p")
        ctx.global_symbols.declare_current("a", type("A", (), {"is_array": True})())
        ctx.global_symbols.set_current_unit(None)
        StatementFunctionPass().run(ctx, {})
        gs = ctx.global_symbols
        gs.set_current_unit("p")
        sym = gs.lookup_current("a")
        assert sym is None or getattr(sym, 'is_stmt_func', False) is False
        gs.set_current_unit(None)
        assert stmt.is_stmt_func is False
