"""Unit tests for procedure designator actuals in function calls and C_FUNLOC."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.compiler_integration
def test_subroutine_actual_in_generic_function_array_constructor_and_c_funloc(tmp_path: Path) -> None:
    gxx = shutil.which("g++")
    if gxx is None:
        pytest.skip("g++ not available")

    mod_path = tmp_path / "m_items.f90"
    mod_path.write_text(
        """module m_items
  use iso_c_binding, only: c_funptr, c_funloc
  implicit none

  abstract interface
    subroutine cb_iface()
    end subroutine cb_iface
  end interface

  type :: item_t
    character(len=16) :: label = ""
  end type item_t

  interface make_item
    module procedure make_item_impl
  end interface make_item

contains

  function make_item_impl(label, cb) result(res)
    character(len=*), intent(in) :: label
    procedure(cb_iface) :: cb
    type(item_t) :: res
    call cb()
    res%label = label
  end function make_item_impl

  subroutine sub_a()
  end subroutine sub_a

  subroutine sub_b()
  end subroutine sub_b

  subroutine collect(items, fp)
    type(item_t), allocatable, intent(out) :: items(:)
    type(c_funptr), intent(out) :: fp
    items = [make_item("a", sub_a), make_item("b", sub_b)]
    fp = c_funloc(sub_a)
  end subroutine collect

end module m_items
""",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(mod_path)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    emitted = ctx._emitted[str(mod_path)]
    cpp_text = emitted["cpp"]
    h_text = emitted["h"]
    assert "f2c::array<f2c_i4, 1>" not in cpp_text
    assert "item_t" in cpp_text

    (tmp_path / "m_items.h").write_text(h_text, encoding="utf-8")
    cpp_file = tmp_path / "m_items.cpp"
    cpp_file.write_text(cpp_text, encoding="utf-8")
    check = subprocess.run(
        [gxx, "-std=c++17", "-fsyntax-only", f"-I{REPO_ROOT / 'src' / 'alforce'}", f"-I{tmp_path}", str(cpp_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert check.returncode == 0, check.stderr
