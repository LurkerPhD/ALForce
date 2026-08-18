"""Unit tests for CallABIClassifierPass ABI classification matrix.

Every argument shape the classifier must distinguish, as a regression net
for predicate widenings: gap_char_arg_call_count (4159bbc9) widened
_is_character_expr to include CHARACTER arrays, silently re-classifying a
CHARACTER array actual (NASTRAN wrtfmt's CHARACTER*1 IFMT(*)) from the
``array`` ABI to ``char_star`` — a build error that only surfaced on the
full NASTRAN rebuild.  This matrix pins the array-vs-scalar-vs-literal
distinction so any future widening breaks a test immediately.
"""

import pytest

from src.passes.call_abi_classifier import CallABIClassifierPass
from src.cpp_ir.cpp_types import (
    CppStringType, CppArrayType, CppFundamentalType,
)
from src.symbol_table import ScopedSymbolTable
from src.hir.nodes import (
    HirSymbol, HirVariable, HirArrayRef, HirLiteral,
)


@pytest.fixture()
def ctx():
    """(cls, gs) with the current unit set for per-unit lookup."""
    gs = ScopedSymbolTable()
    gs.enter_scope("u")
    gs.set_current_unit("u")
    gs.declare_current("scalar_char", HirSymbol(
        name="scalar_char", cpp_name="scalar_char",
        cpp_type=CppStringType(length=1)))
    gs.declare_current("char_array", HirSymbol(
        name="char_array", cpp_name="char_array",
        cpp_type=CppArrayType(
            element_type=CppStringType(length=1),
            extents=["0"], is_assumed_size=True),
        is_array=True))
    gs.declare_current("int_var", HirSymbol(
        name="int_var", cpp_name="int_var",
        cpp_type=CppFundamentalType("f2c_integer", 4)))
    return CallABIClassifierPass(), gs


# ── _classify_char_arg: unknown callee (declared_char_len <= 0) ──

class TestClassifyCharArgUnknownCallee:
    def test_scalar_char_var_is_char_star(self, ctx):
        cls, gs = ctx
        assert cls._classify_char_arg(
            HirVariable(name="scalar_char"), 0, set(), gs, 0) == "char_star"

    def test_char_literal_is_char_star(self, ctx):
        cls, gs = ctx
        assert cls._classify_char_arg(
            HirLiteral(value="'U'", lit_type="CHARACTER"),
            0, set(), gs, 0) == "char_star"

    def test_char_array_var_is_NOT_char_star(self, ctx):
        # REGRESSION NET: 4159bbc9 classified a CHARACTER ARRAY actual as
        # char_star → call site emitted .data() on the prologue's raw
        # pointer (NASTRAN wrtfmt IFMT(*)).  The array must fall through to
        # the ``array`` ABI branch.
        cls, gs = ctx
        assert cls._classify_char_arg(
            HirVariable(name="char_array"), 0, set(), gs, 0) is None

    def test_int_var_is_not_char(self, ctx):
        cls, gs = ctx
        assert cls._classify_char_arg(
            HirVariable(name="int_var"), 0, set(), gs, 0) is None

    def test_int_literal_is_not_char(self, ctx):
        cls, gs = ctx
        assert cls._classify_char_arg(
            HirLiteral(value="1", lit_type="INTEGER"),
            0, set(), gs, 0) is None

    def test_char_array_element_is_char_star(self, ctx):
        # A single element of a CHARACTER array is a scalar CHARACTER value.
        cls, gs = ctx
        assert cls._classify_char_arg(
            HirArrayRef(name="char_array",
                        indices=[HirLiteral(value="1", lit_type="INTEGER")]),
            0, set(), gs, 0) == "char_star"


# ── _classify_arg end-to-end: array-vs-char_star routing ──

class TestClassifyArgRouting:
    def test_char_array_var_routes_to_array(self, ctx):
        cls, gs = ctx
        assert cls._classify_arg(
            HirVariable(name="char_array"), 0, set(), gs,
            unit_names=set(), current_params=set(), all_params=set(),
            declared_char_len=0) == "array"

    def test_scalar_char_var_routes_to_char_star(self, ctx):
        cls, gs = ctx
        assert cls._classify_arg(
            HirVariable(name="scalar_char"), 0, set(), gs,
            unit_names=set(), current_params=set(), all_params=set(),
            declared_char_len=0) == "char_star"

    def test_int_var_routes_to_scalar(self, ctx):
        cls, gs = ctx
        assert cls._classify_arg(
            HirVariable(name="int_var"), 0, set(), gs,
            unit_names=set(), current_params=set(), all_params=set(),
            declared_char_len=0) == "scalar"
