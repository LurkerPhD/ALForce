"""Regression test for allocatable/pointer dummy args in procedure-dummy abstract interfaces."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.compiler_integration
def test_procedure_dummy_allocatable_array_not_repacked(tmp_path: Path) -> None:
    """Passing an allocatable array to a dummy procedure with allocatable intent(out)
    must pass the descriptor directly rather than wrapping it in a temporary."""
    gxx = shutil.which("g++")
    if gxx is None:
        pytest.skip("g++ not available")

    src = tmp_path / "iface_alloc.f90"
    src.write_text(
        """\
module iface_alloc_mod
  implicit none
  type :: item_type
    integer :: x = 0
  end type item_type
  abstract interface
    subroutine collect_if(items)
      import :: item_type
      type(item_type), allocatable, intent(out) :: items(:)
    end subroutine collect_if
  end interface
contains
  subroutine run_collect(collect)
    procedure(collect_if) :: collect
    type(item_type), allocatable :: items(:)
    call collect(items)
  end subroutine run_collect
end module iface_alloc_mod
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    emitted = ctx._emitted[str(src)]
    cpp_text = emitted["cpp"]
    h_text = emitted["h"]
    assert "from_strides" not in cpp_text
    assert "collect(f2c_arg(items))" in cpp_text

    (tmp_path / "iface_alloc.h").write_text(h_text, encoding="utf-8")
    cpp_file = tmp_path / "iface_alloc.cpp"
    cpp_file.write_text(cpp_text, encoding="utf-8")
    check = subprocess.run(
        [gxx, "-std=c++17", "-fsyntax-only", f"-I{REPO_ROOT / 'src' / 'alforce'}", f"-I{tmp_path}", str(cpp_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert check.returncode == 0, check.stderr
