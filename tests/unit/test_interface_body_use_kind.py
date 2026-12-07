"""Unit tests for USE resolution inside INTERFACE procedure bodies."""

from __future__ import annotations

import sys
from pathlib import Path

from alforce.hir.f2cmod import extract_f2cmod_symbols
from alforce.pipeline import cli_main
from tests.unit._helpers import parse_file_entry


def _transpile_files(tmp_path: Path, sources: dict[str, str]) -> dict[str, str]:
    paths: list[str] = []
    for name, text in sources.items():
        p = tmp_path / name
        p.write_text(text, encoding="utf-8")
        paths.append(str(p))
    out = tmp_path / "out"
    old_argv = sys.argv
    try:
        sys.argv = ["alforce", *paths, "-o", str(out), "-q"]
        rc = cli_main()
    finally:
        sys.argv = old_argv
    assert rc == 0
    return {p.name: p.read_text(encoding="utf-8") for p in out.rglob("*.cpp")}


def test_interface_body_use_only_kind_resolves_array_result(tmp_path: Path) -> None:
    """INTERFACE body with USE kind_mod, ONLY: dp resolves REAL(dp) result and dummies."""
    cpps = _transpile_files(
        tmp_path,
        {
            "kind_mod.f90": (
                "module kind_mod\n"
                "  integer, parameter :: dp = 8\n"
                "end module kind_mod\n"
            ),
            "iface_mod.f90": (
                "module iface_mod\n"
                "  interface\n"
                "    function basis(x)\n"
                "      use kind_mod, only : dp\n"
                "      implicit none\n"
                "      real(dp) :: basis(3, 3)\n"
                "      real(dp), intent(in) :: x\n"
                "    end function basis\n"
                "  end interface\n"
                "end module iface_mod\n"
            ),
            "caller.f90": (
                "subroutine caller(y)\n"
                "  use iface_mod\n"
                "  real(8), intent(out) :: y(3, 3)\n"
                "  y = basis(1.0d0)\n"
                "end subroutine caller\n"
            ),
        },
    )
    assert "f2c::call_arr_ret<f2c_r8, 2>" in cpps["caller.cpp"]
    assert "f2c::call_arr_ret<f2c_r4, 2>" not in cpps["caller.cpp"]


def test_interface_body_use_renamed_kind_resolves(tmp_path: Path) -> None:
    """INTERFACE body with USE kind_mod, wp => dp resolves REAL(wp) as f2c_r8."""
    cpps = _transpile_files(
        tmp_path,
        {
            "kind_mod.f90": (
                "module kind_mod\n"
                "  integer, parameter :: dp = 8\n"
                "end module kind_mod\n"
            ),
            "iface_mod.f90": (
                "module iface_mod\n"
                "  interface\n"
                "    function basis(x)\n"
                "      use kind_mod, wp => dp\n"
                "      implicit none\n"
                "      real(wp) :: basis(3, 3)\n"
                "      real(wp), intent(in) :: x\n"
                "    end function basis\n"
                "  end interface\n"
                "end module iface_mod\n"
            ),
            "caller.f90": (
                "subroutine caller(y)\n"
                "  use iface_mod\n"
                "  real(8), intent(out) :: y(3, 3)\n"
                "  y = basis(1.0d0)\n"
                "end subroutine caller\n"
            ),
        },
    )
    assert "f2c::call_arr_ret<f2c_r8, 2>" in cpps["caller.cpp"]


def test_interface_body_use_derived_type_resolves(tmp_path: Path) -> None:
    """INTERFACE body with USE dt_mod, ONLY: pair_t resolves TYPE(pair_t) result."""
    cpps = _transpile_files(
        tmp_path,
        {
            "dt_mod.f90": (
                "module dt_mod\n"
                "  type :: pair_t\n"
                "    integer :: a\n"
                "  end type pair_t\n"
                "end module dt_mod\n"
            ),
            "iface_mod.f90": (
                "module iface_mod\n"
                "  interface\n"
                "    function make_pair(k)\n"
                "      use dt_mod, only : pair_t\n"
                "      implicit none\n"
                "      type(pair_t) :: make_pair\n"
                "      integer, intent(in) :: k\n"
                "    end function make_pair\n"
                "  end interface\n"
                "end module iface_mod\n"
            ),
            "caller.f90": (
                "subroutine caller(out_a)\n"
                "  use iface_mod\n"
                "  use dt_mod\n"
                "  integer, intent(out) :: out_a\n"
                "  type(pair_t) :: p\n"
                "  p = make_pair(42)\n"
                "  out_a = p%a\n"
                "end subroutine caller\n"
            ),
        },
    )
    assert "pair_t F2C_ABI_PROC(make_pair)" in cpps["caller.cpp"]
    assert "f2c::abi_call(F2C_ABI_PROC(make_pair)" in cpps["caller.cpp"]


def test_f2cmod_symbols_include_interface_body_uses(tmp_path: Path) -> None:
    """extract_f2cmod_symbols records modules USEd inside INTERFACE bodies."""
    from alforce.passes.pipeline_def import create_full_pipeline
    from alforce.passes.infrastructure import PassContext

    f90 = tmp_path / "iface_mod.f90"
    f90.write_text(
        "module iface_mod\n"
        "  interface\n"
        "    function basis(x)\n"
        "      use kind_mod, only : dp\n"
        "      real(dp) :: basis(3, 3)\n"
        "      real(dp), intent(in) :: x\n"
        "    end function basis\n"
        "  end interface\n"
        "end module iface_mod\n",
        encoding="utf-8",
    )
    parsed = parse_file_entry({"id": "iface_mod", "path": str(f90), "flags": {}}, [str(tmp_path)], "gfortran")
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({"fortran_compiler": "gfortran"})
    create_full_pipeline().passes[0].run(ctx, {"step": "parse", "files": [parsed]})
    assert ctx.source_program is not None
    syms = extract_f2cmod_symbols(ctx.source_program)
    assert "kind_mod" in syms["uses_modules"]
