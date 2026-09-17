"""
Unit tests for ``src/abi/call_lowering.py`` — ABI argument wrapping.

Covers every ABI classification: scalar, array, char_star (addressable,
temp, assumed-char), char_star_null, external_func, external_dummy,
literal, subroutine_dummy, and the default fallback.
"""

import pytest

from src.abi.call_lowering import wrap_call_arg, _is_simple_var, _is_array_elem_var
from src.cpp_ir.expressions import (
    CppExpression, CppVariableRef, CppLiteral, CppDataRef, CppAddrOf,
    CppF2CArg, CppReinterpretCast, CppFunctionCall,
)
from src.cpp_ir.nodes import CppVarDecl
from src.hir.nodes import HirVariable, HirArrayRef, HirLiteral


def _var(name):
    return HirVariable(name=name)


def _arr_elem(name, idx=1):
    return HirArrayRef(name=name, indices=[HirLiteral(value=str(idx))])


def _cv(name):
    return CppVariableRef(name=name)


# ── helper predicates ───────────────────────────────────────────

class TestHelpers:
    def test_is_simple_var(self):
        assert _is_simple_var(_var("x"))
        assert not _is_simple_var(_arr_elem("a"))

    def test_is_array_elem_var(self):
        assert _is_array_elem_var(_arr_elem("a"))
        assert not _is_array_elem_var(_var("x"))


# ── scalar ──────────────────────────────────────────────────────

class TestScalar:
    def test_wraps_with_addr_of(self):
        wrapped, extra, tc, second = wrap_call_arg("scalar", _cv("x"))
        assert isinstance(wrapped, CppAddrOf)
        assert wrapped.render() == "&x"
        assert extra == []
        assert tc == 0
        assert second is None


# ── array ───────────────────────────────────────────────────────

class TestArray:
    def test_array_actual_goes_through_f2c_arg(self):
        """An array actual must reach the void* slot through ``f2c_arg``.

        Not a bare ``a.data()``: the actual may be a CONST view, and
        ``arr::data()`` has a const overload returning ``const T*``, which
        the callee's ``void*`` cannot bind.  A const view is not an edge
        case — ``[=]`` captures BY VALUE, so an implied-DO lambda's copy of
        the array is const:

            BANDIT_MODULE.cpp:3455: error: invalid conversion from
              'const void*' to 'void*'
            f2c::ido(1, nn, [=](f2c_i4 i){ return std::make_tuple(...,
              F2C_ABI_MODULE(bandit_module, intern)(f2c_arg(int_[(i - 1)]),
                inv.data(), ...)); });

        ``f2c_arg`` is the runtime's const-safe void* adapter and already
        dispatches on ``f2c_has_data_ptr`` — so it takes the ARRAY, never
        ``.data()``.  Passing ``.data()`` would select the SCALAR overload
        (a pointer has no ``.data()`` member), returning the address of the
        pointer temporary instead of the data — a silent wrong answer that
        only a value comparison against gfortran catches.
        """
        wrapped, _, tc, second = wrap_call_arg("array", _cv("a"))
        assert isinstance(wrapped, CppF2CArg)
        assert wrapped.render() == "f2c_arg(a)"

    def test_assumed_size_actual_goes_through_f2c_arg(self):
        # is_raw_ptr marks an ASSUMED-SIZE actual.  It used to mean "already a
        # raw T* — pass it through", because the ABI deref block restored such
        # a dummy as a raw pointer.  It now binds as a non-owning f2c::arr
        # like every other array dummy, so it needs the same wrapping; passing
        # it through is what stopped compiling:
        #
        #   sbdsvdx.cpp:153: error: cannot convert 'f2c::arr<float, 1>' to 'void*'
        #     i = F2C_ABI_PROC(isamax)(f2c_arg(n), d, f2c_arg(f2c_i4(1)));
        wrapped, _, tc, second = wrap_call_arg("array", _cv("p"), is_raw_ptr=True)
        assert wrapped is not None
        assert wrapped.render() == "f2c_arg(p)"


# ── literal ─────────────────────────────────────────────────────

class TestLiteral:
    def test_f2c_arg(self):
        wrapped, _, tc, second = wrap_call_arg("literal", _cv("5"))
        assert isinstance(wrapped, CppF2CArg)


# ── char_star: addressable simple var ───────────────────────────

class TestCharStarAddressable:
    def test_simple_var_data_ref(self):
        wrapped, extra, tc, second = wrap_call_arg("char_star", _cv("s"), ea=_var("s"))
        assert isinstance(wrapped, CppDataRef)
        assert extra == []

    def test_fixed_len_callee_no_second(self):
        _, _, _, second = wrap_call_arg("char_star", _cv("s"), ea=_var("s"),
                                        callee_is_assumed_char=False)
        assert second is None

    def test_assumed_char_with_char_len(self):
        _, _, _, second = wrap_call_arg("char_star", _cv("s"), ea=_var("s"),
                                        char_len=10, callee_is_assumed_char=True)
        assert isinstance(second, CppLiteral)
        assert second.value == "10"

    def test_assumed_char_var_size(self):
        _, _, _, second = wrap_call_arg("char_star", _cv("s"), ea=_var("s"),
                                        callee_is_assumed_char=True)
        assert isinstance(second, CppFunctionCall)
        assert "s.size" in second.name

    def test_array_elem_var_addressable(self):
        wrapped, extra, _, _ = wrap_call_arg("char_star", _cv("a[0]"), ea=_arr_elem("a"))
        assert isinstance(wrapped, CppDataRef)


# ── char_star: non-addressable temp copy ────────────────────────

class TestCharStarTemp:
    def test_with_char_len_creates_fstring_temp(self):
        wrapped, extra, tc, second = wrap_call_arg(
            "char_star", _cv("s"), ea=CppVariableRef(name="s"), char_len=8)
        assert tc == 1
        assert len(extra) == 1
        assert isinstance(extra[0], CppVarDecl)
        assert "f2c::fstring<8>" in extra[0].init_expr.render()

    def test_without_char_len_creates_auto_temp(self):
        wrapped, extra, tc, second = wrap_call_arg(
            "char_star", _cv("s"), ea=CppVariableRef(name="s"))
        assert len(extra) == 1
        assert isinstance(extra[0].init_expr, CppVariableRef)
        assert isinstance(second, CppFunctionCall)
        assert "_f2c_cat_1.size" in second.name


# ── char_star_null ──────────────────────────────────────────────

class TestCharStarNull:
    def test_null_pointer_temp(self):
        wrapped, extra, tc, second = wrap_call_arg("char_star_null", _cv("x"))
        assert tc == 1
        assert len(extra) == 1
        assert isinstance(second, CppLiteral)
        assert second.value == "0"


# ── external_func / external_dummy ──────────────────────────────

class TestExternal:
    def test_external_func_reinterpret(self):
        wrapped, _, tc, second = wrap_call_arg(
            "external_func", _cv("f"), ea=_var("MYFUNC"))
        assert isinstance(wrapped, CppReinterpretCast)
        assert "myfunc_" in wrapped.render()

    def test_external_dummy_param_ref(self):
        wrapped, _, tc, second = wrap_call_arg(
            "external_dummy", _cv("f"), ea=_var("fun"))
        assert wrapped.render() == "_p_fun"


# ── unknown classes ─────────────────────────────────────────────

class TestMisc:
    """An unrecognised ABI class must raise, not quietly wrap.

    Two tests used to live here and asserted the opposite: that
    ``subroutine_dummy`` passes the expression through, and that an invented
    class name ``"unknown_thing"`` yields a ``CppF2CArg``.  Both pinned the
    dispatcher's trailing default as the contract, which is what made the
    defect invisible — an unclassified CHARACTER actual was wrapped WITHOUT
    its hidden length, so the callee read a slot that was never filled.
    ``subroutine_dummy`` had no producer anywhere in the tree (audit R27-2).
    """

    def test_unknown_abi_raises(self):
        from src.abi.arg_classes import UnknownArgAbiClass
        with pytest.raises(UnknownArgAbiClass):
            wrap_call_arg("unknown_thing", _cv("x"))

    def test_the_former_dead_arm_raises_too(self):
        from src.abi.arg_classes import UnknownArgAbiClass
        with pytest.raises(UnknownArgAbiClass):
            wrap_call_arg("subroutine_dummy", _cv("sub"))
