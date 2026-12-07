"""
Unit tests for ``src/cpp_ir/expressions.py`` — CppIR expression nodes.

Each node's ``render()`` method is verified against the expected C++ text
output.  Also tests the ``f2c_arg()`` width-widening logic in CppF2CArg.
"""

import pytest

from alforce.cpp_ir.expressions import (
    CppExpression, CppLiteral, CppVariableRef, CppVoidPtrRef, CppPtrDeref,
    CppF2CArg, CppBinaryOp, CppUnaryOp, CppFunctionCall, CppF2CAbiCall,
    CppArrayRef, CppStringLiteral, CppMemberAccess,
    CppSubstringRef, CppSubstringWrite, CppSliceRef, CppSliceRange,
    CppRowRef, CppColRef,
    CppInitializerList, CppParenExpr, CppDataRef, CppAddrOf,
    CppReinterpretCast, CppStaticCast, CppStringLen, CppFortranArrayRef,
    CppF2CCommonBind, CppDeref, CppPtrAdd, CppLambdaExpr, CppCommaExpr,
    CppFunctionPtrCall, CppTemplateInstantiation,
)


# ── Base / literals / variables ──────────────────────────────────

class TestBase:
    def test_base_render_raises(self):
        with pytest.raises(NotImplementedError):
            CppExpression().render()


class TestLiteral:
    def test_simple_value(self):
        assert CppLiteral(value="42").render() == "42"

    def test_string_value(self):
        assert CppLiteral(value="'x'").render() == "'x'"


class TestVariableRef:
    def test_renders_name(self):
        assert CppVariableRef(name="foo").render() == "foo"

    def test_safe_ident_escaping(self):
        # 'class' is a C++ keyword → escaped to 'class_'
        assert CppVariableRef(name="class").render() == "class_"

    def test_explicit_safe_name(self):
        assert CppVariableRef(name="x", safe_name="x_").render() == "x_"


# ── Pointer / void * ─────────────────────────────────────────────

class TestVoidPtrRef:
    def test_void_ptr(self):
        assert CppVoidPtrRef(name="x").render() == "(void*)&x"


class TestPtrDeref:
    def test_deref(self):
        # Parenthesized by construction: the deref is a postfix TARGET at
        # every use site (an OPTIONAL dummy's ``x%member``), and ``.`` binds
        # tighter than ``*`` (gap_optional_derived_member).
        assert CppPtrDeref(ptr_name="_p_y", target_type="f2c_r4").render() == \
            "(*static_cast<f2c_r4*>(_p_y))"


# ── f2c_arg ABI wrapper ──────────────────────────────────────────

class TestF2CArg:
    def test_integer_literal_widened(self):
        expr = CppF2CArg(inner=CppLiteral(value="5"))
        assert expr.render() == "f2c_arg(f2c_i4(5))"

    def test_negative_integer_literal(self):
        expr = CppF2CArg(inner=CppUnaryOp(op="-", operand=CppLiteral(value="5")))
        assert expr.render() == "f2c_arg(f2c_i4(-(5)))"

    def test_variable_not_widened(self):
        expr = CppF2CArg(inner=CppVariableRef(name="x"))
        assert expr.render() == "f2c_arg(x)"

    def test_float_literal_widened(self):
        expr = CppF2CArg(inner=CppLiteral(value="5.0f"))
        assert expr.render() == "f2c_arg(f2c_r4(5.0f))"

    def test_float_no_f_suffix_not_widened(self):
        expr = CppF2CArg(inner=CppLiteral(value="5.0"))
        assert expr.render() == "f2c_arg(5.0)"

    def test_arithmetic_of_integer_literals_widened(self):
        expr = CppF2CArg(inner=CppBinaryOp(
            left=CppLiteral(value="2"), op=" * ", right=CppLiteral(value="5")))
        assert expr.render() == "f2c_arg(f2c_i4(2 * 5))"

    def test_arithmetic_with_var_not_widened(self):
        expr = CppF2CArg(inner=CppBinaryOp(
            left=CppVariableRef(name="x"), op=" + ", right=CppLiteral(value="1")))
        assert expr.render() == "f2c_arg(x + 1)"


# ── Binary / unary ───────────────────────────────────────────────

class TestBinaryOp:
    def test_simple(self):
        e = CppBinaryOp(left=CppLiteral(value="1"), op=" + ", right=CppLiteral(value="2"))
        assert e.render() == "1 + 2"

    def test_assignment_op(self):
        e = CppBinaryOp(left=CppVariableRef(name="x"), op=" = ",
                        right=CppLiteral(value="0"))
        assert e.render() == "x = 0"

    def test_precedence_left_nested(self):
        # (a + b) * c — nested lower-precedence must be wrapped
        inner = CppBinaryOp(left=CppVariableRef(name="a"), op=" + ",
                            right=CppVariableRef(name="b"))
        outer = CppBinaryOp(left=inner, op=" * ", right=CppVariableRef(name="c"))
        assert outer.render() == "(a + b) * c"

    def test_precedence_right_assoc_wrap(self):
        # a - (b - c) — right child equal precedence wrapped
        inner = CppBinaryOp(left=CppVariableRef(name="b"), op=" - ",
                            right=CppVariableRef(name="c"))
        outer = CppBinaryOp(left=CppVariableRef(name="a"), op=" - ", right=inner)
        assert outer.render() == "a - (b - c)"

    def test_no_unneeded_wrap(self):
        # (a * b) + c — child higher precedence, no parens needed
        inner = CppBinaryOp(left=CppVariableRef(name="a"), op=" * ",
                            right=CppVariableRef(name="b"))
        outer = CppBinaryOp(left=inner, op=" + ", right=CppVariableRef(name="c"))
        assert outer.render() == "a * b + c"


class TestUnaryOp:
    def test_render(self):
        e = CppUnaryOp(op="-", operand=CppVariableRef(name="x"))
        assert e.render() == "-(x)"


# ── Calls ────────────────────────────────────────────────────────

class TestFunctionCall:
    def test_no_args(self):
        assert CppFunctionCall(name="f").render() == "f()"

    def test_with_args(self):
        e = CppFunctionCall(name="f2c::foo", args=[CppLiteral(value="1")])
        assert e.render() == "f2c::foo(1)"

    def test_multiple_args(self):
        e = CppFunctionCall(name="f", args=[CppVariableRef(name="a"),
                                            CppVariableRef(name="b")])
        assert e.render() == "f(a, b)"


class TestF2CAbiCall:
    def test_plain(self):
        e = CppF2CAbiCall(name="sub_", args=[CppLiteral(value="1")])
        assert e.render() == "F2C_ABI_PROC(sub_)(1)"

    def test_module(self):
        e = CppF2CAbiCall(name="sub_", mod_name="m", args=[CppLiteral(value="1")])
        assert e.render() == "F2C_ABI_MODULE(m, sub_)(1)"


# ── Array refs ───────────────────────────────────────────────────

class TestArrayRef:
    # ``CppArrayRef`` is the FLAT subscript node (a bare C array, a pointer,
    # or a container with no array-element operator()); a site whose declared
    # type DOES carry operator() sets ``elem_form`` from ``elem_form_of``
    # (OP_CALL) and then renders the Fortran form.  Both are pinned here so
    # the two spellings cannot silently swap.
    def test_single_index(self):
        e = CppArrayRef(name="a", indices=[CppLiteral(value="0")])
        assert e.render() == "a[0]"

    def test_multi_index(self):
        e = CppArrayRef(name="a", indices=[CppLiteral(value="i"), CppLiteral(value="j")])
        assert e.render() == "a[i, j]"

    def test_op_call_form_is_fortran_style(self):
        """The declared type says "operator() exists" → ``a(i, j)``."""
        from alforce.cpp_ir.expressions import OP_CALL
        e = CppArrayRef(name="a", indices=[CppLiteral(value="i"), CppLiteral(value="j")],
                        elem_form=OP_CALL)
        assert e.render() == "a(i, j)"

    def test_op_call_single_index(self):
        from alforce.cpp_ir.expressions import OP_CALL
        e = CppArrayRef(name="a", indices=[CppLiteral(value="i")], elem_form=OP_CALL)
        assert e.render() == "a(i)"


class TestFortranArrayRef:
    def test_fortran_style(self):
        e = CppFortranArrayRef(name="a", indices=[CppVariableRef(name="i")])
        assert e.render() == "a(i)"


# ── Strings / substrings ─────────────────────────────────────────

class TestStringLiteral:
    def test_render(self):
        assert CppStringLiteral(value='"hi"').render() == '"hi"'


class TestSubstringRef:
    def test_full_range(self):
        e = CppSubstringRef(name="s", lo=CppLiteral(value="1"), hi=CppLiteral(value="3"))
        assert e.render() == "s({1, 3})"

    def test_open_end(self):
        e = CppSubstringRef(name="s", lo=CppLiteral(value="2"))
        assert e.render() == "s({2, static_cast<int>(s.len())})"

    def test_open_start(self):
        e = CppSubstringRef(name="s", hi=CppLiteral(value="3"))
        assert e.render() == "s({1, 3})"

    def test_open_start_uses_owner_len(self):
        # lo present, hi elided → the owner's own len() resolves the bound.
        # It is NOT the old ``-1`` marker: that marker was indistinguishable
        # from a bound that IS -1, so ``c(:-1)`` (a zero-length substring)
        # read back as the whole string.
        e = CppSubstringRef(name="s", lo=CppLiteral(value="1"))
        assert e.render() == "s({1, static_cast<int>(s.len())})"

    def test_char_array_slice(self):
        e = CppSubstringRef(name="arr", lo=CppLiteral(value="1"), hi=CppLiteral(value="2"),
                            is_char_array=True)
        assert e.render() == "arr({1, 2})"

    def test_char_array_slice_with_indices(self):
        e = CppSubstringRef(name="arr", lo=CppLiteral(value="1"), hi=CppLiteral(value="2"),
                            is_char_array=True, indices=[CppLiteral(value="1")])
        assert e.render() == "arr(1)({1, 2})"

    def test_keyword_name_escaped(self):
        e = CppSubstringRef(name="class", lo=CppLiteral(value="1"), hi=CppLiteral(value="2"))
        assert e.render() == "class_({1, 2})"


class TestSubstringWrite:
    def test_write(self):
        e = CppSubstringWrite(name="s", lo=CppLiteral(value="1"), hi=CppLiteral(value="2"),
                              value=CppStringLiteral(value='"x"'))
        assert e.render() == 's({1, 2}) = "x"'


class TestSliceRef:
    def test_render(self):
        e = CppSliceRef(name="a", slices=[CppSliceRange(lo="1", hi="3")])
        assert e.render() == "a({1, 3})"

    def test_render_index_dim(self):
        # Scalar subscript → bare index on the mixed slice() overload.
        e = CppSliceRef(name="a", slices=[CppSliceRange(kind="index", lo="2"),
                                          CppSliceRange(lo="1", hi="3")])
        assert e.render() == "a(2, {1, 3})"

    def test_render_strided(self):
        # A stepped section takes the SAME brace notation as a unit-step one
        # — ``{lo, hi, step}`` — because the runtime's brace overload routes
        # a stepped triple to slice_stride.  The old explicit
        # ``.slice(f2c::range{...})`` spelling existed only because the brace
        # form used to drop the step silently.
        e = CppSliceRef(name="a", slices=[CppSliceRange(lo="1", hi="9", step="2")])
        assert e.render() == "a({1, 9, 2})"


class TestRowRef:
    def test_render(self):
        e = CppRowRef(name="a", row_index=CppLiteral(value="1"))
        assert e.render() == "a.row(1)"


class TestColRef:
    def test_render(self):
        e = CppColRef(name="a", col_index=CppLiteral(value="1"))
        assert e.render() == "a.col(1)"


# ── Misc expressions ─────────────────────────────────────────────

class TestInitializerList:
    def test_render(self):
        e = CppInitializerList(elements=[CppLiteral(value="1"), CppLiteral(value="2")])
        assert e.render() == "{1, 2}"

    def test_empty(self):
        assert CppInitializerList().render() == "{}"


class TestParenExpr:
    def test_render(self):
        e = CppParenExpr(inner=CppLiteral(value="x"))
        assert e.render() == "(x)"


class TestDataRef:
    def test_render(self):
        e = CppDataRef(inner=CppVariableRef(name="a"))
        assert e.render() == "a.data()"


class TestAddrOf:
    def test_render(self):
        e = CppAddrOf(inner=CppVariableRef(name="x"))
        assert e.render() == "&x"


class TestReinterpretCast:
    def test_default_void(self):
        e = CppReinterpretCast(inner=CppLiteral(value="x"))
        assert e.render() == "reinterpret_cast<void*>(x)"

    def test_explicit_target(self):
        e = CppReinterpretCast(target_type="f2c_r4*", inner=CppLiteral(value="p"))
        assert e.render() == "reinterpret_cast<f2c_r4*>(p)"



class TestStaticCast:
    def test_render(self):
        e = CppStaticCast(target_type="f2c_i4", inner=CppLiteral(value="1.5"))
        assert e.render() == "static_cast<f2c_i4>(1.5)"


class TestStringLen:
    def test_render(self):
        e = CppStringLen(inner=CppVariableRef(name="s"))
        assert e.render() == "s.len()"


class TestF2CCommonBind:
    def test_render(self):
        e = CppF2CCommonBind(block_name="blk_", members=["a", "b"])
        assert e.render() == "F2C_COMMON(blk), a, b"

    def test_trailing_underscore_stripped(self):
        # 'blk_' → 'blk' before safe_ident
        e = CppF2CCommonBind(block_name="blk_")
        assert e.render() == "F2C_COMMON(blk), "

    def test_keyword_block_escaped(self):
        # F2C_COMMON(block) macro appends the ABI '_' (block##_ →
        # common_binder(class_)), so a keyword-named block is left as-is here.
        e = CppF2CCommonBind(block_name="class")
        assert e.render() == "F2C_COMMON(class), "


class TestDeref:
    def test_render(self):
        e = CppDeref(inner=CppVariableRef(name="p"))
        assert e.render() == "*p"


class TestPtrAdd:
    def test_render(self):
        e = CppPtrAdd(base=CppVariableRef(name="p"), offset="4")
        assert e.render() == "p + 4"


class TestLambdaExpr:
    def test_render(self):
        e = CppLambdaExpr(params=["f2c_i4 x"], body=CppLiteral(value="x"))
        assert e.render() == "[&](f2c_i4 x){ return x; }"

    def test_with_return_type(self):
        e = CppLambdaExpr(params=["int x"], body=CppLiteral(value="x"), return_type="int")
        assert e.render() == "[&](int x) -> int{ return x; }"


class TestCommaExpr:
    def test_render(self):
        e = CppCommaExpr(left=CppVariableRef(name="a"), right=CppVariableRef(name="b"))
        assert e.render() == "(a, b)"


class TestFunctionPtrCall:
    def test_render(self):
        e = CppFunctionPtrCall(ptr_name="_p_fun", return_type="f2c_r4", n_args=1,
                               call_args=[CppLiteral(value="1")])
        assert e.render() == "(*reinterpret_cast<f2c_r4(*)(void*)>(_p_fun))(1)"

    def test_multi_arg(self):
        e = CppFunctionPtrCall(ptr_name="_p_fun", return_type="void", n_args=2,
                               call_args=[CppLiteral(value="1"), CppLiteral(value="2")])
        assert e.render() == "(*reinterpret_cast<void(*)(void*, void*)>(_p_fun))(1, 2)"


class TestTemplateInstantiation:
    def test_std_array_braces(self):
        e = CppTemplateInstantiation(template_name="std::array", template_args=["int", "2"],
                                     ctor_args=[CppLiteral(value="1"), CppLiteral(value="2")],
                                     is_aggregate=True)
        assert e.render() == "std::array<int, 2>{1, 2}"

    def test_generic_parens(self):
        e = CppTemplateInstantiation(template_name="f2c::arr", template_args=["int", "2"],
                                     ctor_args=[CppLiteral(value="1")])
        assert e.render() == "f2c::arr<int, 2>(1)"


# ── Member access / void cast ────────────────────────────────────

class TestMemberAccess:
    def test_render(self):
        e = CppMemberAccess(target=CppVariableRef(name="obj"), member="field")
        assert e.render() == "obj.field"

    def test_nested(self):
        inner = CppMemberAccess(target=CppVariableRef(name="a"), member="b")
        assert CppMemberAccess(target=inner, member="c").render() == "a.b.c"
