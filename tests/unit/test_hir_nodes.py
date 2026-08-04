"""
Unit tests for ``src/hir/nodes.py`` — HIR node data structures.

Covers HirUnit kind predicates and the construction of key HIR statement
and expression nodes (field defaults and inheritance).
"""

import pytest

from src.hir.nodes import (
    HirUnit, HirUnitKind, HirSymbol, HirParam, HirAssignment, HirCall,
    HirLiteral, HirVariable, HirBinaryOp, HirUnaryOp, HirFunctionCall,
    HirGoto, HirReturn, HirStop, HirDoLoop, HirIf, HirSelectCase,
    HirCase, HirIoStmt, HirFormat, HirExpr, HirArrayRef,
)


class TestHirUnit:
    def test_default_is_program(self):
        assert HirUnit().kind == HirUnitKind.PROGRAM

    def test_is_function(self):
        assert HirUnit(kind=HirUnitKind.FUNCTION).is_function

    def test_fields(self):
        u = HirUnit(kind=HirUnitKind.SUBROUTINE, name="mysub",
                    source_file="f.f", is_recursive=True)
        assert u.name == "mysub"
        assert u.source_file == "f.f"
        assert u.is_recursive


class TestHirSymbol:
    def test_defaults(self):
        s = HirSymbol(name="x")
        assert s.name == "x"
        assert s.dimensions == []

    def test_f90_attribute_fields(self):
        # F90 attributes must survive AST → HIR (audit finding #7): the
        # ALLOCATABLE / INTENT / PUBLIC / PRIVATE / PURE attributes are
        # carried on HirSymbol so downstream passes can consume them.
        s = HirSymbol(name="b", is_allocatable=True, intent="OUT",
                      is_private=True, is_pure=False)
        assert s.is_allocatable is True
        assert s.intent == "OUT"
        assert s.is_private is True
        assert s.is_public is False
        assert s.is_pure is False


class TestHirUnitPure:
    def test_is_pure_default_false(self):
        assert HirUnit().is_pure is False

    def test_is_pure_roundtrip(self):
        assert HirUnit(kind=HirUnitKind.FUNCTION, name="f",
                       is_pure=True).is_pure is True


class TestHirStatements:
    def test_assignment_fields(self):
        a = HirAssignment(target=HirVariable(name="x"), value=HirLiteral(value="1"))
        assert isinstance(a.target, HirVariable)
        assert isinstance(a.value, HirLiteral)

    def test_call_args(self):
        c = HirCall(name="sub", args=[HirVariable(name="a")])
        assert c.name == "sub"
        assert c.args[0].name == "a"

    def test_goto(self):
        assert HirGoto(label=100).label == 100

    def test_do_loop_defaults(self):
        dl = HirDoLoop()
        assert dl.body == []

    def test_return(self):
        assert HirReturn() is not None

    def test_stop(self):
        assert HirStop() is not None

    def test_if_elseif_chain(self):
        h = HirIf(condition=HirVariable(name="c"), then_body=[],
                  else_if_blocks=[], else_body=[])
        assert isinstance(h.condition, HirVariable)


class TestHirExpressions:
    def test_literal(self):
        lit = HirLiteral(value="42", lit_type="INTEGER")
        assert lit.value == "42"
        assert isinstance(lit, HirExpr)

    def test_variable(self):
        v = HirVariable(name="foo")
        assert v.name == "foo"

    def test_binary_op_children(self):
        b = HirBinaryOp(left=HirVariable(name="a"), op="+",
                        right=HirVariable(name="b"))
        assert b.op == "+"
        assert isinstance(b.left, HirVariable)

    def test_unary_op(self):
        u = HirUnaryOp(op="-", operand=HirVariable(name="x"))
        assert u.op == "-"

    def test_function_call(self):
        fc = HirFunctionCall(name="sin", args=[HirVariable(name="x")])
        assert fc.name == "sin"

    def test_array_ref(self):
        ar = HirArrayRef(name="a", indices=[HirLiteral(value="1")])
        assert ar.name == "a"
        assert len(ar.indices) == 1


class TestHirIo:
    def test_io_stmt_fields(self):
        io = HirIoStmt(io_type="WRITE", unit="6")
        assert io.io_type == "WRITE"
        assert io.unit == "6"

    def test_format(self):
        f = HirFormat(label=100, format_string="'(I5)'")
        assert f.label == 100
        assert f.format_string == "'(I5)'"
