"""
Branch-coverage completion tests for ``src/cpp_ir/expressions.py``.

Targets the specific decision points that the initial ``test_cpp_expressions.py``
did not touch: f2c_arg width-widening edge cases, binary-op child fallback,
substring/write slice variants, and nil-child renders.
"""

import pytest

from src.cpp_ir.expressions import (
    CppF2CArg, CppLiteral, CppUnaryOp, CppBinaryOp, CppParenExpr,
    CppVariableRef, CppSubstringRef, CppSubstringWrite, CppSliceRef,
    CppSliceRange, CppRowRef, CppColRef, CppReinterpretCast, CppFortranArrayRef,
    CppF2CCommonBind, CppStringLen, FLAT, OP_CALL,
)
from src.cpp_ir.cpp_types import CppArrayType, CppStringType
from src.lowering.expr_hir import elem_form_of
from src.lowering.expr_hir import is_bare_array_view
from src.type_mapping import module_array_is_farrs


# ── f2c_arg width-widening edge cases ───────────────────────────

class TestF2CArgEdges:
    def test_literal_not_integer_string(self):
        # '5x' is not a pure integer literal string
        expr = CppF2CArg(inner=CppLiteral(value="5x"))
        assert expr.render() == "f2c_arg(5x)"

    def test_literal_with_float_lit_type_not_widened_as_int(self):
        # lit_type='REAL' → not widened as integer
        expr = CppF2CArg(inner=CppLiteral(value="5", lit_type="REAL"))
        assert expr.render() == "f2c_arg(5)"

    def test_literal_empty_value(self):
        # empty literal string → _is_integer_literal returns False
        expr = CppF2CArg(inner=CppLiteral(value=""))
        assert expr.render() == "f2c_arg()"

    def test_literal_negative_dash_only(self):
        # '-' alone → strip → empty → not digit
        expr = CppF2CArg(inner=CppLiteral(value="-"))
        assert expr.render() == "f2c_arg(-)"

    def test_unary_op_not_minus_not_widened(self):
        # CppUnaryOp with op != '-' → not widened as integer literal
        expr = CppF2CArg(inner=CppUnaryOp(op="+", operand=CppLiteral(value="5")))
        assert expr.render() == "f2c_arg(+(5))"

    def test_paren_wrapping_integer_literal(self):
        # CppParenExpr around integer literal → widened
        expr = CppF2CArg(inner=CppParenExpr(inner=CppLiteral(value="5")))
        assert expr.render() == "f2c_arg(f2c_i4((5)))"

    def test_unknown_expr_type_not_widened(self):
        # A node that is not Literal/UnaryOp/BinaryOp/Paren → False
        expr = CppF2CArg(inner=CppVariableRef(name="x"))
        assert expr.render() == "f2c_arg(x)"

    def test_none_inner_renders_empty(self):
        # nil inner now renders valid empty C++ text instead of AttributeError
        expr = CppF2CArg(inner=None)
        assert expr.render() == "f2c_arg()"


# ── Binary op child fallback ─────────────────────────────────────

class TestBinaryOpEdges:
    def test_binary_op_with_none_child(self):
        # right child None → render child returns ""
        expr = CppBinaryOp(left=CppLiteral(value="a"), op=" + ", right=None)
        assert expr.render() == "a + "

    def test_binary_op_left_none(self):
        expr = CppBinaryOp(left=None, op=" + ", right=CppLiteral(value="b"))
        assert expr.render() == " + b"

    def test_binary_op_both_none(self):
        expr = CppBinaryOp(left=None, op=" + ", right=None)
        assert expr.render() == " + "


# ── Substring variants ───────────────────────────────────────────

class TestSubstringEdges:
    def test_no_bounds_defaults_to_substr_from(self):
        # no lo, no hi → defaults through the lo branch (substr_from(1))
        e = CppSubstringRef(name="s", lo=None, hi=None)
        assert e.render() == "s({1, -1})"

    def test_open_start_only_hi(self):
        # hi present, lo absent
        e = CppSubstringRef(name="s", lo=None, hi=CppLiteral(value="3"))
        assert e.render() == "s({1, 3})"

    def test_char_array_no_bounds(self):
        # is_char_array with no lo/hi → just the name
        e = CppSubstringRef(name="arr", is_char_array=True)
        assert e.render() == "arr"

    def test_char_array_with_step(self):
        # is_char_array with lo/hi/step → slice_stride
        e = CppSubstringRef(name="arr", lo=CppLiteral(value="1"), hi=CppLiteral(value="5"),
                            step=CppLiteral(value="2"), is_char_array=True)
        assert e.render() == "arr.slice_stride({1, 5, 2})"

    def test_char_array_step_default_no_stride(self):
        # step defaults to None → slice, not slice_stride
        e = CppSubstringRef(name="arr", lo=CppLiteral(value="1"), hi=CppLiteral(value="5"),
                            is_char_array=True)
        assert e.render() == "arr({1, 5})"

    def test_char_array_with_indices(self):
        # An array that CARRIES its own lower bound (f2c::arr) → operator().
        e = CppSubstringRef(name="arr", lo=CppLiteral(value="1"), hi=CppLiteral(value="2"),
                            is_char_array=True, indices=[CppLiteral(value="1")])
        assert e.render() == "arr(1)({1, 2})"

    def test_assumed_size_char_array_with_indices(self):
        # ASSUMED-SIZE character array dummy (f2c::fstring_view): its ``[i]``
        # is the 0-based ELEMENT access; ``operator()(i)`` is a 1-based
        # character index returning ``char``, so ``(1).slice(...)`` cannot
        # compile (that was the 28-case TEST 1 CPP_BUILD_FAIL).
        e = CppSubstringRef(name="strings", lo=CppLiteral(value="1"), hi=CppLiteral(value="2"),
                            is_char_array=True, indices=[CppLiteral(value="1")],
                            elem_form=FLAT)
        assert e.render() == "strings[(1) - 1]({1, 2})"

    def test_char_array_element_substr_uses_the_arrays_own_bound(self):
        # ``character(len=80), dimension(11:21) :: ftn`` — the runtime arr
        # CARRIES lbound 11 and its operator() subtracts it, so a flat
        # ``[(i) - 1]`` reads element ``i - 11`` (NASTRAN-95 printed NONE for
        # every /funits/ unit name: T00-00-1A).
        e = CppSubstringRef(name="ftn", lo=CppLiteral(value="1"), hi=CppLiteral(value="4"),
                            indices=[CppLiteral(value="15")])
        assert e.render() == "ftn(15)({1, 4})"

    def test_raw_array_element_substr_offsets_by_its_own_bound(self):
        # A raw C array (fixed-size member / external-module bare array) has
        # no operator(); it is flat 0-based and must offset by ITS bound.
        e = CppSubstringRef(name="m", lo=CppLiteral(value="1"), hi=CppLiteral(value="4"),
                            indices=[CppLiteral(value="15")],
                            elem_form=FLAT, raw_array_lb="11")
        assert e.render() == "m[(15) - 11]({1, 4})"


class TestSubstringWriteEdges:
    def test_default_bounds(self):
        e = CppSubstringWrite(name="s", value=CppLiteral(value='"x"'))
        assert e.render() == 's({1, 1}) = "x"'

    def test_with_indices(self):
        e = CppSubstringWrite(name="s", lo=CppLiteral(value="1"), hi=CppLiteral(value="2"),
                              value=CppLiteral(value='"y"'),
                              indices=[CppLiteral(value="2")])
        assert e.render() == 's(2)({1, 2}) = "y"'

    def test_no_value(self):
        e = CppSubstringWrite(name="s", lo=CppLiteral(value="1"), hi=CppLiteral(value="2"))
        assert e.render() == "s({1, 2}) = "


# ── Slice / Row / Col nil index fallback ─────────────────────────

class TestSliceRowColEdges:
    def test_slice_empty(self):
        e = CppSliceRef(name="a")
        assert e.render() == "a()"

    def test_row_nil_index(self):
        e = CppRowRef(name="a")
        assert e.render() == "a.row(1)"

    def test_col_nil_index(self):
        e = CppColRef(name="a")
        assert e.render() == "a.col(1)"


# ── Reinterpret / fortran-array / string-len nil inner ──────────

class TestNilInnerEdges:
    def test_reinterpret_nil_inner_renders_empty(self):
        e = CppReinterpretCast()
        assert e.render() == "reinterpret_cast<void*>()"

    def test_fortran_array_ref_default_indices(self):
        e = CppFortranArrayRef(name="a")
        assert e.render() == "a()"

    def test_string_len_default_inner_renders_empty(self):
        e = CppStringLen()
        assert e.render() == ".len()"

    def test_common_bind_no_underscore(self):
        e = CppF2CCommonBind(block_name="blk")
        assert e.render() == "F2C_COMMON(blk), "

    def test_unary_plus_on_literal_widened_as_float_check(self):
        # unary '+' (not '-') on a literal → NOT an integer literal expr
        expr = CppF2CArg(inner=CppUnaryOp(op="+", operand=CppLiteral(value="3")))
        assert expr.render() == "f2c_arg(+(3))"

    def test_char_array_hi_without_lo(self):
        # is_char_array with only hi → lo defaults to "1" → slice({1, 3})
        e = CppSubstringRef(name="arr", hi=CppLiteral(value="3"), is_char_array=True)
        assert e.render() == "arr({1, 3})"

    def test_reinterpret_with_inner_non_void_target(self):
        e = CppReinterpretCast(target_type="f2c_r4*", inner=CppLiteral(value="p"))
        assert e.render() == "reinterpret_cast<f2c_r4*>(p)"


# ── Explicit safe_name short-circuit branches ───────────────────

class TestSafeNameShortCircuit:
    """Nodes with a pre-set safe_name skip the safe_ident() call in
    __post_init__ — exercising the ``if not self.safe_name`` false branch."""

    def test_substring_ref_explicit_safe_name(self):
        e = CppSubstringRef(name="s", safe_name="s_x", lo=CppLiteral(value="1"))
        assert e.render() == "s_x({1, -1})"

    def test_substring_write_explicit_safe_name(self):
        e = CppSubstringWrite(name="s", safe_name="s_x",
                              lo=CppLiteral(value="1"), hi=CppLiteral(value="2"),
                              value=CppLiteral(value='"z"'))
        assert e.render() == 's_x({1, 2}) = "z"'

    def test_slice_ref_explicit_safe_name(self):
        e = CppSliceRef(name="a", safe_name="a_x",
                        slices=[CppSliceRange(lo="1", hi="2")])
        assert e.render() == "a_x({1, 2})"

    def test_row_ref_explicit_safe_name(self):
        e = CppRowRef(name="a", safe_name="a_x", row_index=CppLiteral(value="2"))
        assert e.render() == "a_x.row(2)"

    def test_col_ref_explicit_safe_name(self):
        e = CppColRef(name="a", safe_name="a_x", col_index=CppLiteral(value="2"))
        assert e.render() == "a_x.col(2)"

    def test_fortran_array_ref_explicit_safe_name(self):
        e = CppFortranArrayRef(name="a", safe_name="a_x",
                               indices=[CppLiteral(value="1")])
        assert e.render() == "a_x(1)"

    def test_common_bind_explicit_safe_block(self):
        e = CppF2CCommonBind(block_name="blk_", safe_block="blk")
        assert e.render() == "F2C_COMMON(blk), "


# ── Binary precedence branch completion ──────────────────────────

class TestPrecedenceBranches:
    def test_unknown_op_uses_default_precedence(self):
        # ops not in _CPP_BINOP_PRECEDENCE default to 99 → no wrapping
        inner = CppBinaryOp(left=CppVariableRef(name="a"), op=" ** ",
                            right=CppVariableRef(name="b"))
        outer = CppBinaryOp(left=inner, op=" ** ", right=CppVariableRef(name="c"))
        assert outer.render() == "a ** b ** c"

    def test_lower_prec_child_wrapped_on_left(self):
        # child precedence lower than parent on left side → wrapped.
        # e.g. `a && b + c` → `a && (b + c)`? No — C++ needs `&&` wrapped
        # when it is the child of `+`; here + (6) child of && (14) is higher
        # precedence so NO wrap.  The wrap case is a low-precedence child.
        # + is 6, && is 14; && (higher number = lower prec) as child of + :
        inner = CppBinaryOp(left=CppVariableRef(name="a"), op=" && ",
                            right=CppVariableRef(name="b"))
        outer = CppBinaryOp(left=inner, op=" + ", right=CppVariableRef(name="c"))
        assert outer.render() == "(a && b) + c"

    def test_and_inside_plus_wrapped(self):
        # `(a && b) + c` — && (14) child of + (6) must be wrapped
        inner = CppBinaryOp(left=CppVariableRef(name="a"), op=" && ",
                            right=CppVariableRef(name="b"))
        outer = CppBinaryOp(left=CppVariableRef(name="x"), op=" * ", right=inner)
        assert outer.render() == "x * (a && b)"

    def test_higher_prec_child_not_wrapped_on_right(self):
        # child precedence higher on right → no wrap
        inner = CppBinaryOp(left=CppVariableRef(name="a"), op=" * ",
                            right=CppVariableRef(name="b"))
        outer = CppBinaryOp(left=CppVariableRef(name="x"), op=" + ", right=inner)
        assert outer.render() == "x + a * b"


# ── The element form is DERIVED, not chosen ──────────────────────
#
# The defect this pins: three independent booleans, each set by a call site,
# so a new container silently fell through to another container's spelling
# and 28 TEST 1 cases broke.  The form must come from the DECLARED TYPE.

class TestElemFormIsDerived:
    def test_operator_call_is_the_default(self):
        # f2c::arr / a native descriptor / a multi-dim local char array:
        # the base carries its own bound, so a bare `a(i)` is right.
        assert elem_form_of(None) == OP_CALL

    def test_assumed_char_element_array_is_op_call(self):
        # A CHARACTER array with a runtime element length is declared
        # `f2c::fstrs_view`, whose `operator()(i)` IS the element access
        # (1-based, returning the element as a CHARACTER).  It used to be a
        # bare `fstring_view` reached through a 0-based `operator[]`, which
        # made this the one FLAT answer that was not C storage.
        cat = CppArrayType(element_type=CppStringType(length=0),
                           extents=["31"], lower_bounds=["1"])
        assert elem_form_of(cat) == OP_CALL

    def test_bare_array_view_is_never_flat_now(self):
        # There is no bare C array left for the FLAT answer to describe: the
        # runtime defines NO ``operator[]`` at all, and every declaration is
        # a container with a 1-based ``operator()``.  ``is_bare_array_view``
        # is kept as a named predicate (so its several readers answer in one
        # place while they are unwound) but it is unconditionally False, and
        # the element form is OP_CALL for every shape.
        #
        # This test used to assert the opposite for a NON-literal extent
        # (``extents=["n"]``, ``is_c_array=True``): that shape was a raw C
        # array, so subscripting it as a container was a build error.  The
        # declaration side is what changed — a symbolic extent now reaches
        # the emitter as a container too (that is the whole point of the
        # change), so the two sides still agree.
        cat = CppArrayType(element_type=CppStringType(length=8),
                           extents=["31"], lower_bounds=["1"])
        assert module_array_is_farrs(cat) is True
        assert is_bare_array_view(cat) is False
        assert cat.is_c_array is False
        assert elem_form_of(cat) == OP_CALL
        cat_dyn = CppArrayType(element_type=CppStringType(length=8),
                               extents=["n"], lower_bounds=["1"])
        assert is_bare_array_view(cat_dyn) is False
        assert elem_form_of(cat_dyn) == OP_CALL

    def test_every_shape_is_op_call(self):
        # The form is no longer DERIVED from the shape at all — that
        # derivation is what kept disagreeing with the declaration (an
        # assumed-size dummy declared ``f2c::array`` answered FLAT and
        # emitted ``y[(1) - 1]``).  Including ``assumed_size``: its last
        # extent is the binder's placeholder, so nothing can be built from
        # the SHAPE, but its DECLARATION is still a container.
        assert elem_form_of(None, assumed_size=True) == OP_CALL
        assert elem_form_of(None) == OP_CALL

    def test_both_containers_cannot_share_one_spelling(self):
        # The two families render DIFFERENTLY from the same index — this is
        # why one spelling could not serve both, and why the form must be
        # carried rather than inferred at each call site.
        op = CppSubstringRef(name="ftn", lo=CppLiteral(value="1"),
                             hi=CppLiteral(value="4"),
                             indices=[CppLiteral(value="15")])
        flat = CppSubstringRef(name="ftn", lo=CppLiteral(value="1"),
                               hi=CppLiteral(value="4"),
                               indices=[CppLiteral(value="15")],
                               elem_form=FLAT)
        assert op.render() == "ftn(15)({1, 4})"
        assert flat.render() == "ftn[(15) - 1]({1, 4})"
        assert op.render() != flat.render()

    def test_read_and_write_agree_on_the_form(self):
        # One statement must not address two elements: the write prefix and
        # its own `hi` resolution both key on elem_form.
        w = CppSubstringWrite(name="s", lo=CppLiteral(value="1"),
                              hi=CppLiteral(value="2"),
                              value=CppLiteral(value='"y"'),
                              indices=[CppLiteral(value="2")], elem_form=FLAT)
        assert w.render() == 's[(2) - 1]({1, 2}) = "y"'
