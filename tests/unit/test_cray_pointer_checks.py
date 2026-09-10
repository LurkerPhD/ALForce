"""Unit tests for Cray pointer semantic checks.

Covers audit finding #9: the Cray pointer resolver must perform semantic
analysis (pointer-is-integer, pointee not initialized, pointee not
ALLOCATABLE/TARGET) instead of deferring all error detection to the
backend C++ compiler.
"""

import pytest

from src.passes.cray_pointer_resolver import CrayPointerResolverPass
from src.passes.infrastructure import PassContext
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirCrayPointerStmt, HirCrayPointerPair, HirSymbol,
)
from src.cpp_ir.cpp_types import CppFundamentalType


def _make_ctx(units, cray_map):
    ctx = PassContext()
    ctx.hir_units = units
    ctx._cray_pointer_map = cray_map
    return ctx


def _cray_stmt(pairs):
    return HirCrayPointerStmt(pairs=[HirCrayPointerPair(
        pointer_name=p, pointee_name=e) for p, e in pairs])


def _sym(name, **kw):
    defaults = dict(
        cpp_type=None, is_array=False, is_cray_pointee=False,
        cray_pointer_name="", init_value=None, init_value_str="",
        is_allocatable=False, is_f90_target=False, is_common=False,
    )
    defaults.update(kw)
    return HirSymbol(name=name, **defaults)


def _make_unit_ctx(cray_map, pointer=None, pointee=None):
    """Build a context with one PROGRAM unit named 'p' and given symbols."""
    unit = HirUnit(kind=HirUnitKind.PROGRAM, name="p",
                   body=[_cray_stmt(cray_map)])
    ctx = _make_ctx([unit], cray_map)
    for nm, sym in [("ptr", pointer), ("a", pointee)]:
        if sym is not None:
            ctx.global_symbols[nm] = sym
    return ctx


def _codes(r):
    return {d.code for d in r.diagnostics.diagnostics}


class TestCrayPointerChecks:
    def test_valid_pointer_no_warning(self):
        ptr = _sym("ptr", cpp_type=CppFundamentalType("f2c_i8", 8))
        pointee = _sym("a", is_array=True)
        ctx = _make_unit_ctx({("p", "a"): "ptr"}, pointer=ptr, pointee=pointee)
        r = CrayPointerResolverPass().run(ctx, {})
        assert "W031" not in _codes(r)

    def test_pointer_declared_real_warns(self):
        ptr = _sym("ptr", cpp_type=CppFundamentalType("f2c_real", 8))
        pointee = _sym("a", is_array=True)
        ctx = _make_unit_ctx({("p", "a"): "ptr"}, pointer=ptr, pointee=pointee)
        r = CrayPointerResolverPass().run(ctx, {})
        assert "W031" in _codes(r)

    @pytest.mark.parametrize("name,size", [
        ("f2c_integer", 4), ("f2c_i1", 1), ("f2c_i2", 2),
        ("f2c_i4", 4), ("f2c_i8", 8), ("f2c_i16", 16),
    ])
    def test_pointer_declared_integer_kinds_no_warning(self, name, size):
        # W031 says "must be an integer variable" — every INTEGER kind
        # satisfies it.  The local kind list used to miss f2c_i1/f2c_i16
        # (audit round 17 F-5: a drifted copy of
        # cpp_types.is_integer_cpp_type).
        ptr = _sym("ptr", cpp_type=CppFundamentalType(name, size))
        pointee = _sym("a", is_array=True)
        ctx = _make_unit_ctx({("p", "a"): "ptr"}, pointer=ptr, pointee=pointee)
        r = CrayPointerResolverPass().run(ctx, {})
        assert "W031" not in _codes(r)

    def test_pointer_array_warns(self):
        from src.cpp_ir.cpp_types import CppArrayType
        ptr = _sym("ptr", is_array=True,
                   cpp_type=CppArrayType(
                       element_type=CppFundamentalType("f2c_i8", 8),
                       extents=["10"]))
        pointee = _sym("a", is_array=True)
        ctx = _make_unit_ctx({("p", "a"): "ptr"}, pointer=ptr, pointee=pointee)
        r = CrayPointerResolverPass().run(ctx, {})
        assert "W030" in _codes(r)

    def test_pointee_initialized_warns(self):
        ptr = _sym("ptr", cpp_type=CppFundamentalType("f2c_i8", 8))
        pointee = _sym("a", is_array=True, init_value="5", init_value_str="5")
        ctx = _make_unit_ctx({("p", "a"): "ptr"}, pointer=ptr, pointee=pointee)
        r = CrayPointerResolverPass().run(ctx, {})
        assert "W032" in _codes(r)

    def test_pointee_allocatable_warns(self):
        ptr = _sym("ptr", cpp_type=CppFundamentalType("f2c_i8", 8))
        pointee = _sym("a", is_array=True, is_allocatable=True)
        ctx = _make_unit_ctx({("p", "a"): "ptr"}, pointer=ptr, pointee=pointee)
        r = CrayPointerResolverPass().run(ctx, {})
        assert "W033" in _codes(r)

    def test_pointee_target_warns(self):
        ptr = _sym("ptr", cpp_type=CppFundamentalType("f2c_i8", 8))
        pointee = _sym("a", is_array=True, is_f90_target=True)
        ctx = _make_unit_ctx({("p", "a"): "ptr"}, pointer=ptr, pointee=pointee)
        r = CrayPointerResolverPass().run(ctx, {})
        assert "W034" in _codes(r)


class TestCrayPointerResolverEndToEnd:
    def test_marks_pointee_and_pointer_names(self):
        ptr = _sym("ptr", cpp_type=CppFundamentalType("f2c_i8", 8))
        pointee = _sym("a", is_array=True,
                       cpp_type=CppFundamentalType("f2c_real", 8))
        ctx = _make_unit_ctx({("p", "a"): "ptr"}, pointer=ptr, pointee=pointee)
        r = CrayPointerResolverPass().run(ctx, {})
        sym = ctx.global_symbols["a"]
        assert sym.is_cray_pointee is True
        assert sym.cray_pointer_name == "ptr"
        assert "ptr" in ctx.cray_pointer_names

    def test_precomputes_pointee_structures(self):
        """The resolver pre-computes the project-wide pointee structures
        decl_hir reads — guards the per-unit merged-view re-scan removal
        (O(total symbols) per file, quadratic over a large project)."""
        ptr = _sym("ptr", cpp_type=CppFundamentalType("f2c_i8", 8))
        pointee = _sym("a", is_array=True)
        ctx = _make_unit_ctx({("p", "a"): "ptr"}, pointer=ptr, pointee=pointee)
        CrayPointerResolverPass().run(ctx, {})
        assert ctx.cray_pointer_names == {"ptr"}
        assert ctx.cray_pointee_names == {"a"}
        assert ctx.cray_ptr_to_pointees == {"ptr": {"a"}}

    def test_implicit_decls_use_precomputed_pointee_sets(self):
        """build_implicit_decls reads the precomputed sets and still emits
        the pointee declaration (behavior preserved without re-scanning)."""
        from src.lowering.decl_hir import build_implicit_decls
        from src.lowering.expr_hir import LowerContext
        from src.cpp_ir.nodes import CppVarDecl
        ptr = _sym("ptr", cpp_type=CppFundamentalType("f2c_i8", 8))
        pointee = _sym("a", is_array=True,
                       cpp_type=CppFundamentalType("f2c_real", 8))
        ctx = _make_unit_ctx({("p", "a"): "ptr"}, pointer=ptr, pointee=pointee)
        CrayPointerResolverPass().run(ctx, {})
        lctx = LowerContext(
            unit_name="p",
            global_symbols=ctx.global_symbols,
            cray_pointer_names=ctx.cray_pointer_names,
            cray_pointee_names=ctx.cray_pointee_names,
            cray_ptr_to_pointees=ctx.cray_ptr_to_pointees,
        )
        decls = build_implicit_decls({"a"}, [], lctx)
        names = {d.name for d in decls if isinstance(d, CppVarDecl)}
        assert "a" in names
