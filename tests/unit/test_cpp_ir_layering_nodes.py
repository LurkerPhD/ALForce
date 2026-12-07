"""Unit tests for CppConstCast, CppSubscript, and CppIndirectCall expression nodes."""

from __future__ import annotations

from alforce.cpp_ir import (
    CppConstCast,
    CppIndirectCall,
    CppLiteral,
    CppSubscript,
    CppUnaryOp,
    CppVariableRef,
)
from alforce.cpp_ir.expressions import CppReinterpretCast, contains_call, rewrite_child_expressions
from alforce.cpp_ir.transform import _expr_children


def test_cpp_const_cast_render_and_children() -> None:
    inner = CppVariableRef(name="x")
    node = CppConstCast(target_type="char*", inner=inner)
    assert node.render() == "const_cast<char*>(x)"
    assert _expr_children(node) == [inner]
    assert not contains_call(node)

    deref = CppUnaryOp(op="*", operand=node)
    assert deref.render() == "*const_cast<char*>(x)"

    def rename(e):
        if isinstance(e, CppVariableRef) and e.name == "x":
            return CppVariableRef(name="y")
        return e

    rewrite_child_expressions(node, rename)
    assert node.render() == "const_cast<char*>(y)"


def test_cpp_subscript_render_and_children() -> None:
    target = CppReinterpretCast(target_type="int*", inner=CppVariableRef(name="p"))
    index = CppLiteral(value="0")
    plain = CppSubscript(target=target, index=index)
    parenthesized = CppSubscript(target=target, index=index, parenthesize_target=True)

    assert plain.render() == "reinterpret_cast<int*>(p)[0]"
    assert parenthesized.render() == "(reinterpret_cast<int*>(p))[0]"
    assert _expr_children(plain) == [target, index]
    assert not contains_call(plain)

    rewrite_child_expressions(
        plain,
        lambda e: CppLiteral(value="1") if isinstance(e, CppLiteral) else e,
    )
    assert plain.render() == "reinterpret_cast<int*>(p)[1]"


def test_cpp_indirect_call_render_contains_call_and_children() -> None:
    callee = CppVariableRef(name="fn")
    arg1 = CppVariableRef(name="a")
    arg2 = CppLiteral(value="2")

    call = CppIndirectCall(callee=callee, args=[arg1, arg2])
    paren_call = CppIndirectCall(callee=callee, args=[arg1], parenthesize_callee=True)

    assert call.render() == "fn(a, 2)"
    assert paren_call.render() == "(fn)(a)"
    assert contains_call(call)
    assert _expr_children(call) == [callee, arg1, arg2]

    rewrite_child_expressions(
        call,
        lambda e: CppVariableRef(name="b") if isinstance(e, CppVariableRef) and e.name == "a" else e,
    )
    assert call.render() == "fn(b, 2)"
