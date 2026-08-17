"""
Regression tests for bugs discovered while building the unit-test suite.

Three issues, each with a failing test that documents the CORRECT behavior:

1. ``CppStatement.from_dict`` does not reconstruct nested CppType /
   CppExpression objects — they collapse into plain dicts.  A round-trip
   through to_dict → from_dict must yield the original object graph.

2. ``CppReinterpretCast`` / ``CppStringLen`` / ``CppF2CArg`` with a nil
   inner expression raise ``AttributeError`` in ``render()`` instead of
   producing valid C++ text.

3. ``ArrayType(base='REAL', ...)`` without an explicit ``element_type``
   falls back to ``f2c_integer`` instead of deriving the element type
   from ``base``.
"""

import pytest

from src.cpp_ir.nodes import (
    CppStatement, CppVarDecl, CppExprStmt, CppReturn, CppIf, CppWhile,
    CppFor, CppSwitch, CppCase, CppWhereStmt, CppElsewhere,
    CppForallStmt, CppForallIndex,
)
from src.cpp_ir.expressions import (
    CppLiteral, CppVariableRef, CppBinaryOp, CppReinterpretCast,
    CppStringLen, CppF2CArg,
)
from src.cpp_ir.cpp_types import (
    CppFundamentalType, CppArrayType, CppStringType,
)
from src.ast_nodes import ArrayType, FortranType
from src.type_mapping import fortran_to_cpp_type


# ═════════════════════════════════════════════════════════════════
# Issue 1: serialization round-trip must rebuild nested typed objects
# ═════════════════════════════════════════════════════════════════

class TestSerializationRoundtrip:
    def _rt(self, node):
        return CppStatement.from_dict(node.to_dict())

    def test_var_decl_type_rebuilt(self):
        n = CppVarDecl(name="x", type=CppFundamentalType("f2c_i4", 4))
        n2 = self._rt(n)
        assert isinstance(n2.type, CppFundamentalType)
        assert n2.type.name == "f2c_i4"
        assert n2.type.size == 4

    def test_var_decl_init_expr_rebuilt(self):
        n = CppVarDecl(name="x", init_expr=CppLiteral(value="42"))
        n2 = self._rt(n)
        assert isinstance(n2.init_expr, CppLiteral)
        assert n2.init_expr.value == "42"

    def test_expr_stmt_binary_rebuilt(self):
        expr = CppBinaryOp(left=CppVariableRef(name="a"), op=" = ",
                           right=CppVariableRef(name="b"))
        n = CppExprStmt(expr_obj=expr)
        n2 = self._rt(n)
        assert isinstance(n2.expr_obj, CppBinaryOp)
        assert isinstance(n2.expr_obj.left, CppVariableRef)
        assert n2.expr_obj.op == " = "

    def test_return_value_expr_rebuilt(self):
        n = CppReturn(value_expr=CppLiteral(value="1"))
        n2 = self._rt(n)
        assert isinstance(n2.value_expr, CppLiteral)

    def test_if_cond_rebuilt(self):
        n = CppIf(cond_obj=CppVariableRef(name="c"))
        n2 = self._rt(n)
        assert isinstance(n2.cond_obj, CppVariableRef)

    def test_while_cond_rebuilt(self):
        n = CppWhile(cond_obj=CppLiteral(value="1"))
        n2 = self._rt(n)
        assert isinstance(n2.cond_obj, CppLiteral)

    def test_for_cond_rebuilt(self):
        n = CppFor(init="i=1", cond_obj=CppVariableRef(name="i"), incr="i++")
        n2 = self._rt(n)
        assert isinstance(n2.cond_obj, CppVariableRef)

    def test_var_decl_array_type_rebuilt(self):
        arr = CppArrayType(element_type=CppFundamentalType("f2c_real", 4),
                           extents=["10"])
        n = CppVarDecl(name="a", type=arr)
        n2 = self._rt(n)
        assert isinstance(n2.type, CppArrayType)
        assert isinstance(n2.type.element_type, CppFundamentalType)
        assert n2.type.element_type.name == "f2c_real"
        assert n2.type.extents == ["10"]

    def test_var_decl_string_type_rebuilt(self):
        n = CppVarDecl(name="s", type=CppStringType(length=10))
        n2 = self._rt(n)
        assert isinstance(n2.type, CppStringType)
        assert n2.type.length == 10

    def test_switch_cases_and_bodies_rebuilt(self):
        n = CppSwitch(expr_obj=CppVariableRef(name="x"),
                      cases=[CppCase(value="1", body=[CppExprStmt(
                          expr_obj=CppVariableRef(name="y"))])])
        n2 = self._rt(n)
        assert isinstance(n2.expr_obj, CppVariableRef)
        assert isinstance(n2.cases[0], CppCase)
        assert isinstance(n2.cases[0].body[0], CppExprStmt)
        assert isinstance(n2.cases[0].body[0].expr_obj, CppVariableRef)

    def test_where_elsewhere_rebuilt(self):
        n = CppWhereStmt(body=[], elsewhere=[CppElsewhere(body=[CppExprStmt(
            expr_obj=CppVariableRef(name="z"))])])
        n2 = self._rt(n)
        assert isinstance(n2.elsewhere[0], CppElsewhere)
        assert isinstance(n2.elsewhere[0].body[0], CppExprStmt)

    def test_forall_indices_rebuilt(self):
        n = CppForallStmt(indices=[CppForallIndex(var="i", start="1", end="10")])
        n2 = self._rt(n)
        assert isinstance(n2.indices[0], CppForallIndex)
        assert n2.indices[0].end == "10"


# ═════════════════════════════════════════════════════════════════
# Issue 2: nil inner must render valid C++, not raise AttributeError
# ═════════════════════════════════════════════════════════════════

class TestNilInnerRender:
    """Issue 2 regression: nil inner must render valid C++, not raise
    AttributeError.  Asserts the exercised nil-inner state and that
    render() succeeds — the bug was a crash, not a specific text shape."""

    def test_reinterpret_cast_nil_inner(self):
        expr = CppReinterpretCast()
        assert expr.inner is None  # nil-inner is the exercised state
        assert expr.render()  # must not raise AttributeError

    def test_string_len_nil_inner(self):
        expr = CppStringLen()
        assert expr.inner is None
        assert expr.render()

    def test_f2c_arg_nil_inner(self):
        expr = CppF2CArg(inner=None)
        assert expr.inner is None
        assert expr.render()


# ═════════════════════════════════════════════════════════════════
# Issue 3: ArrayType without element_type derives from base
# ═════════════════════════════════════════════════════════════════

class TestArrayTypeBaseDerivation:
    def test_real_array_derives_f2c_real(self):
        ft = ArrayType(base="REAL", dimensions=[[1, 10]])
        cpp = fortran_to_cpp_type(ft)
        assert isinstance(cpp.element_type, CppFundamentalType)
        assert cpp.element_type.name == "f2c_real"

    def test_integer_array_derives_f2c_integer(self):
        ft = ArrayType(base="INTEGER", dimensions=[[1, 5]])
        cpp = fortran_to_cpp_type(ft)
        assert cpp.element_type.name == "f2c_integer"

    def test_character_array_derives_string(self):
        ft = ArrayType(base="CHARACTER", length=8, dimensions=[[1, 5]])
        cpp = fortran_to_cpp_type(ft)
        assert isinstance(cpp.element_type, CppStringType)
        assert cpp.element_type.length == 8

    def test_kind_suffix_array(self):
        ft = ArrayType(base="INTEGER*8", dimensions=[[1, 3]])
        cpp = fortran_to_cpp_type(ft)
        assert cpp.element_type.name == "f2c_i8"

    def test_explicit_element_type_still_wins(self):
        ft = ArrayType(base="REAL", dimensions=[[1, 2]],
                       element_type=FortranType(base="INTEGER"))
        cpp = fortran_to_cpp_type(ft)
        assert cpp.element_type.name == "f2c_integer"
