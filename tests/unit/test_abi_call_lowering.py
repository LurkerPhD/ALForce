"""
Unit tests for ``src/abi/call_lowering.py`` and Path A call argument ABI lowering.

Covers every ABI classification via ``wrap_call_arg`` (scalar, array, char_star,
char_star_null, external_func, external_dummy, literal, unknown classes) and
verifies Path A ``BoundLowering`` call argument emission for real Fortran calls.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from src.abi.call_lowering import _is_array_elem_var, _is_simple_var, wrap_call_arg
from src.cpp_ir.expressions import (
    CppAddrOf,
    CppDataRef,
    CppF2CArg,
    CppFunctionCall,
    CppLiteral,
    CppReinterpretCast,
    CppVariableRef,
)
from src.cpp_ir.nodes import CppVarDecl
from src.passes.infrastructure import PassContext, PassResult
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _var(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name)


def _arr_elem(name: str, idx: int = 1) -> SimpleNamespace:
    return SimpleNamespace(name=name, indices=[SimpleNamespace(value=str(idx))])


def _cv(name: str) -> CppVariableRef:
    return CppVariableRef(name=name)


def _run_path_a(tmp_path: Path, name: str, code: str) -> tuple[PassContext, PassResult, Path]:
    src = tmp_path / name
    src.write_text(code, encoding="utf-8")
    preproc = _build_preproc_file_record(
        {"id": src.stem, "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(preproc)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    return ctx, res, src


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
        """An array actual must reach the void* slot through ``f2c_arg``."""
        wrapped, _, tc, second = wrap_call_arg("array", _cv("a"))
        assert isinstance(wrapped, CppF2CArg)
        assert wrapped.render() == "f2c_arg(a)"

    def test_assumed_size_actual_goes_through_f2c_arg(self):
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
        _, _, _, second = wrap_call_arg(
            "char_star", _cv("s"), ea=_var("s"), callee_is_assumed_char=False
        )
        assert second is None

    def test_assumed_char_with_char_len(self):
        _, _, _, second = wrap_call_arg(
            "char_star", _cv("s"), ea=_var("s"), char_len=10, callee_is_assumed_char=True
        )
        assert isinstance(second, CppLiteral)
        assert second.value == "10"

    def test_assumed_char_var_size(self):
        _, _, _, second = wrap_call_arg(
            "char_star", _cv("s"), ea=_var("s"), callee_is_assumed_char=True
        )
        assert isinstance(second, CppFunctionCall)
        assert "s.size" in second.name

    def test_array_elem_var_addressable(self):
        wrapped, extra, _, _ = wrap_call_arg("char_star", _cv("a[0]"), ea=_arr_elem("a"))
        assert isinstance(wrapped, CppDataRef)


# ── char_star: non-addressable temp copy ────────────────────────


class TestCharStarTemp:
    def test_with_char_len_creates_fstring_temp(self):
        wrapped, extra, tc, second = wrap_call_arg(
            "char_star", _cv("s"), ea=CppVariableRef(name="s"), char_len=8
        )
        assert tc == 1
        assert len(extra) == 1
        assert isinstance(extra[0], CppVarDecl)
        assert "f2c::fstring<8>" in extra[0].init_expr.render()

    def test_without_char_len_creates_auto_temp(self):
        wrapped, extra, tc, second = wrap_call_arg(
            "char_star", _cv("s"), ea=CppVariableRef(name="s")
        )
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
            "external_func", _cv("f"), ea=_var("MYFUNC")
        )
        assert isinstance(wrapped, CppReinterpretCast)
        assert "myfunc_" in wrapped.render()

    def test_external_dummy_param_ref(self):
        wrapped, _, tc, second = wrap_call_arg(
            "external_dummy", _cv("f"), ea=_var("fun")
        )
        assert wrapped.render() == "_p_fun"


# ── unknown classes ─────────────────────────────────────────────


class TestMisc:
    def test_unknown_abi_raises(self):
        from src.abi.arg_classes import UnknownArgAbiClass

        with pytest.raises(UnknownArgAbiClass):
            wrap_call_arg("unknown_thing", _cv("x"))

    def test_the_former_dead_arm_raises_too(self):
        from src.abi.arg_classes import UnknownArgAbiClass

        with pytest.raises(UnknownArgAbiClass):
            wrap_call_arg("subroutine_dummy", _cv("sub"))


# ── Path A end-to-end call ABI lowering ─────────────────────────


class TestPathACallLowering:
    def test_scalar_array_char_and_external_call_wrapping(self, tmp_path: Path):
        code = (
            "subroutine callee(x, arr, s, fn)\n"
            "  integer :: x, arr(*)\n"
            "  character(len=*) :: s\n"
            "  integer, external :: fn\n"
            "  x = fn(arr(1))\n"
            "end subroutine callee\n\n"
            "integer function myfunc(k)\n"
            "  integer :: k\n"
            "  myfunc = k + 1\n"
            "end function myfunc\n\n"
            "program main\n"
            "  integer :: n, a(4)\n"
            "  character(len=6) :: txt\n"
            "  integer, external :: myfunc\n"
            "  n = 1\n"
            "  a = 2\n"
            "  txt = 'hello'\n"
            "  call callee(n, a, txt, myfunc)\n"
            "  call callee(5, a, 'world', myfunc)\n"
            "end program main\n"
        )
        ctx, res, src = _run_path_a(tmp_path, "call_abi.f90", code)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        cpp = ctx._emitted[str(src)]["cpp"]
        assert "F2C_ABI_PROC(callee)(" in cpp
        assert "f2c_arg(" in cpp
        assert "reinterpret_cast<void*>(&myfunc_)" in cpp
        assert "f2c::len<f2c_i4>(txt)" in cpp
        assert 'f2c::char_value("world")' in cpp
