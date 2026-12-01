"""Bit-op width placeholder resolution in ``intrinsics.runtime_name`` and Path A lowering.

The runtime paths at both widths are exercised by
``tests/runtime/runtime_width_paths_compile.cpp``; here we test the Python
table substitution (``{w}`` resolved once from width) and Path A PARAMETER /
runtime ``NOT`` and ``ISHFT`` emission at ``int_width=4`` and ``int_width=8``.
"""

from __future__ import annotations

from pathlib import Path

from src.intrinsics import runtime_name
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def test_runtime_name_resolves_width_placeholder_once():
    assert runtime_name("NOT", int_width=4) == "f2c::bit_not<f2c_i4>"
    assert runtime_name("NOT", int_width=8) == "f2c::bit_not<f2c_i8>"
    assert runtime_name("ISHFT", int_width=8) == "f2c::ishft"
    assert "{w}" not in runtime_name("NOT", int_width=4)
    assert "{w}" not in runtime_name("NOT", int_width=8)


def test_path_a_not_and_ishft_emit_clean_widths_without_placeholders(tmp_path: Path):
    src = tmp_path / "bit_widths.f90"
    src.write_text(
        "program bit_widths\n"
        "  implicit none\n"
        "  integer, parameter :: pnot = not(0)\n"
        "  integer, parameter :: psh = ishft(ishft(0, 1), -1)\n"
        "  integer :: x, y\n"
        "  x = 0\n"
        "  y = not(x) + ishft(ishft(x, 1), -1) + pnot + psh\n"
        "  y = ishft(shift=x, i=1) + ishft(1_4, x) + y\n"
        "  print *, y\n"
        "end program bit_widths\n",
        encoding="utf-8",
    )
    for width in (4, 8):
        preproc = _build_preproc_file_record(
            {"id": src.stem, "path": str(src), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        ctx = PassContext.from_config({
            "int_width": width,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        })
        res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        cpp = ctx._emitted[str(src)]["cpp"]
        assert "{w}" not in cpp
        assert f"f2c::bit_not<f2c_i{width}>" in cpp
        assert f"f2c::ishft(static_cast<f2c_i{width}>(1), x)" in cpp
        assert "f2c::ishft(static_cast<f2c_i4>(f2c_i4(1)), x)" in cpp
        assert f"f2c::bit_not<f2c_i{width}><f2c_i{width}>" not in cpp


def _compile_unit(tmp_path: Path, name: str, code: str, width: int) -> str:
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
        "int_width": width,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    return ctx._emitted[str(src)]["cpp"]


def test_bit_operand_and_mask_kind_projections_scalar(tmp_path: Path) -> None:
    code = (
        "subroutine s(n, a1, b1, out_ib, out_kw, out_m8, out_m1, out_md, out_lz, out_tz, out_pc)\n"
        "  implicit none\n"
        "  integer, intent(in) :: n\n"
        "  integer(1), intent(in) :: a1, b1\n"
        "  integer, intent(out) :: out_ib, out_kw, out_md, out_lz, out_tz, out_pc\n"
        "  integer(8), intent(out) :: out_m8\n"
        "  integer(1), intent(out) :: out_m1\n"
        "  out_ib = ibits(1, 0, n)\n"
        "  out_kw = ibits(len=n, pos=0, i=1)\n"
        "  out_m8 = maskl(n, kind=8)\n"
        "  out_m1 = maskr(n, 1)\n"
        "  out_md = maskl(n)\n"
        "  out_lz = leadz(a1 + b1)\n"
        "  out_tz = trailz(a1 + b1)\n"
        "  out_pc = popcnt(a1 + b1)\n"
        "end subroutine s\n"
    )
    for width in (4, 8):
        cpp = _compile_unit(tmp_path, f"bit_scalar_{width}.f90", code, width)
        assert f"f2c::ibits(static_cast<f2c_i{width}>(1), 0, n)" in cpp
        assert cpp.count(f"f2c::ibits(static_cast<f2c_i{width}>(1), 0, n)") == 2
        assert "f2c::maskl(static_cast<f2c_i8>(n))" in cpp
        assert "f2c::maskr(static_cast<f2c_i1>(n))" in cpp
        assert f"f2c::maskl(static_cast<f2c_i{width}>(n))" in cpp
        assert f"f2c::leadz<f2c_i{width}>(static_cast<f2c_i1>(" in cpp
        assert f"f2c::trailz<f2c_i{width}>(static_cast<f2c_i1>(" in cpp
        assert f"f2c::popcnt<f2c_i{width}>(static_cast<f2c_i1>(" in cpp


def test_bit_operand_and_mask_kind_projections_elemental(tmp_path: Path) -> None:
    code = (
        "subroutine se(arr, arr1, out_sh, out_ib, out_is, out_m8, out_md)\n"
        "  implicit none\n"
        "  integer, intent(in) :: arr(2)\n"
        "  integer(1), intent(in) :: arr1(2)\n"
        "  integer, intent(out) :: out_sh(2), out_ib(2), out_is(2), out_md(2)\n"
        "  integer(8), intent(out) :: out_m8(2)\n"
        "  out_sh = ishftc(shift=arr, i=1)\n"
        "  out_ib = ibits(1, 0, arr)\n"
        "  out_is = ibset(0, arr)\n"
        "  out_m8 = maskl(arr, kind=8)\n"
        "  out_md = maskr(arr1)\n"
        "end subroutine se\n"
    )
    for width in (4, 8):
        cpp = _compile_unit(tmp_path, f"bit_elem_{width}.f90", code, width)
        assert f"f2c::ishftc(static_cast<f2c_i{width}>(1), _f2c_ea1.flat_elem(_f2c_ei))" in cpp
        assert f"f2c::ibits(static_cast<f2c_i{width}>(1), 0, _f2c_ea2.flat_elem(_f2c_ei))" in cpp
        assert f"f2c::ibset(static_cast<f2c_i{width}>(0), _f2c_ea1.flat_elem(_f2c_ei))" in cpp
        assert "f2c::maskl(static_cast<f2c_i8>(_f2c_ea0.flat_elem(_f2c_ei)))" in cpp
        assert f"f2c::maskr(static_cast<f2c_i{width}>(_f2c_ea0.flat_elem(_f2c_ei)))" in cpp
