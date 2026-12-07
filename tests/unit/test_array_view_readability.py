"""Unit tests for readable dummy-argument array view bindings (f2c::view / f2c::view_lb)."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from alforce.abi.calling import expand_void_params
from alforce.cpp_ir.cpp_types import CppArrayType, CppFundamentalType
from alforce.cpp_ir.nodes import CppParam
from alforce.pipeline import cli_main


def _transpile_fortran(src_text: str, *, int_width: int = 4) -> str:
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        f90 = root / "probe.f90"
        out = root / "out"
        f90.write_text(src_text, encoding="utf-8")
        argv = ["alforce", str(f90), "-o", str(out), "-q"]
        if int_width == 8:
            argv.append("--int8")
        old_argv = sys.argv
        try:
            sys.argv = argv
            rc = cli_main()
        finally:
            sys.argv = old_argv
        assert rc == 0
        return (out / "probe.cpp").read_text(encoding="utf-8")


def _arr_param(
    name: str,
    extents: list[str],
    *,
    elem: str = "f2c_r8",
    elem_size: int = 8,
    lower_bounds: list[str] | None = None,
    is_bind_c_byaddr: bool = False,
) -> CppParam:
    return CppParam(
        name=name,
        type=CppArrayType(
            element_type=CppFundamentalType(elem, elem_size),
            extents=extents,
            lower_bounds=lower_bounds or ["1"] * len(extents),
        ),
        is_void_ptr=True,
        is_bind_c_byaddr=is_bind_c_byaddr,
    )


class TestArrayViewCallingUnit:
    def test_runtime_1d_and_2d_use_f2c_view(self) -> None:
        deref_1d, _ = expand_void_params([_arr_param("x", ["n"])])
        assert "auto x = f2c::view<f2c_r8>(_p_x, n);" in deref_1d

        deref_2d, _ = expand_void_params([_arr_param("a", ["m", "n"])])
        assert "auto a = f2c::view<f2c_r8>(_p_a, m, n);" in deref_2d

    def test_non_std_lower_bound_uses_view_lb_and_dims(self) -> None:
        deref, _ = expand_void_params([
            _arr_param("a", ["m", "n"], lower_bounds=["0", "-2"]),
        ])
        assert (
            "auto a = f2c::view_lb<f2c_r8>(_p_a, f2c::dims(m, n), f2c::dims(0, -2));"
            in deref
        )

    def test_bind_c_byaddr_keeps_explicit_cast_form(self) -> None:
        deref, _ = expand_void_params([
            _arr_param("a", ["n"], is_bind_c_byaddr=True),
        ])
        joined = "\n".join(deref)
        assert "f2c::view<" not in joined
        assert "reinterpret_cast<f2c_r8*>(_p_a)" in joined


class TestArrayViewEndToEndLowering:
    def test_1d_and_2d_runtime_extents_and_farrs_fast_path(self) -> None:
        cpp = _transpile_fortran("""\
subroutine sub(n, m, x, a, b, c)
    integer, intent(in) :: n, m
    real(8), intent(inout) :: x(n), a(m, n), b(0:n-1), c(3, 4)
    x(1) = a(1, 1) + b(0) + c(1, 1)
end subroutine
""")
        assert "auto x = f2c::view<f2c_r8>(_p_x, n);" in cpp
        assert "auto a = f2c::view<f2c_r8>(_p_a, m, n);" in cpp
        assert "f2c::view_lb<f2c_r8>(_p_b, f2c::dims(" in cpp
        assert "f2c::dims(0))" in cpp
        assert "f2c::dims(static_cast<int>(" not in cpp
        # Compile-time-shaped dummy keeps farrs_view (f2c::ext<...>) fast path.
        assert "f2c::ext<3, 4, 1, 1>" in cpp

    def test_i8_build_emits_view_without_narrowing_literal_array(self) -> None:
        cpp = _transpile_fortran("""\
subroutine sub_i8(n, x, b)
    integer, intent(in) :: n
    integer, intent(inout) :: x(n), b(0:n-1)
    x(1) = b(0)
end subroutine
""", int_width=8)
        assert "auto x = f2c::view<f2c_i8>(_p_x, n);" in cpp
        assert "auto b = f2c::view_lb<f2c_i8>(_p_b, f2c::dims(" in cpp
