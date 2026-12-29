"""Unit test for _call_slot.py:1319+1645 single-copy invariant on parenthesized arrays.

Passing a parenthesized array `(a)` previously copied the array in
`_adapt_section_or_copy_in` (`copy_array_value` / `char_array_pack`) and then
copied it a second time in `_materialize_non_definable_actual` (`value_of`),
plus a third value copy in `_build_descriptor_actual` (`auto _array = ...`).
With `SlotState.ownership == OwnershipKind.OWNED_TEMP`, each parenthesized
array call must perform at most ONE copy (zero `f2c::value_of` calls).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module m_gap_paren_arr_single_copy
  implicit none
contains
  subroutine take_int_expl(x)
    integer :: x(3)
    print '(A,3(1X,I0))', 'INT_EXPL', x
  end subroutine take_int_expl

  subroutine take_int_desc(x)
    integer :: x(:)
    print '(A,3(1X,I0))', 'INT_DESC', x
  end subroutine take_int_desc

  subroutine take_char_expl(x)
    character(len=*) :: x(2)
    print '(A,2(1X,A))', 'CHAR_EXPL', x(1), x(2)
  end subroutine take_char_expl

  subroutine take_char_desc(x)
    character(len=*) :: x(:)
    print '(A,2(1X,A))', 'CHAR_DESC', x(1), x(2)
  end subroutine take_char_desc
end module m_gap_paren_arr_single_copy

program gap_paren_arr_single_copy
  use m_gap_paren_arr_single_copy
  implicit none
  integer :: a(3)
  character(len=4) :: ca(2)

  a = [1, 2, 3]
  ca = ['abcd', 'efgh']
  call take_int_expl((a))
  call take_int_desc((a))
  call take_char_expl((ca))
  call take_char_desc((ca))
end program gap_paren_arr_single_copy
"""


def test_parenthesized_array_single_copy_invariant(tmp_path: Path) -> None:
    f90 = tmp_path / "gap_paren_arr_single_copy.f90"
    f90.write_text(_SOURCE, encoding="utf-8")

    gf_exe = tmp_path / "ref_gf"
    gf_comp = subprocess.run(
        ["gfortran", "-O2", "-J", str(tmp_path), str(f90), "-o", str(gf_exe)],
        capture_output=True,
        text=True,
    )
    assert gf_comp.returncode == 0, gf_comp.stderr
    gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True)
    assert gf_run.returncode == 0, gf_run.stderr

    ctx, result, _ = _run_bound_pipeline(f90, fail_fast=True)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(f90)]
    cpp_code = emitted["cpp"]

    # Single-copy invariant: owned copies from _adapt_section_or_copy_in must NOT
    # be copied a second time via f2c::value_of, nor by-value into _array.
    main_body = cpp_code[cpp_code.index("void MAIN__") :]
    assert "f2c::value_of(" not in main_body, (
        f"Double copy detected (f2c::value_of after copy_array_value/char_array_pack):\n{main_body}"
    )
    assert "auto _f2c_arg_0_array =" not in main_body, (
        f"Extra value copy into _array detected (should bind auto&):\n{main_body}"
    )

    (tmp_path / f"{f90.stem}.h").write_text(emitted["h"], encoding="utf-8")
    cpp = tmp_path / f"{f90.stem}.cpp"
    cpp.write_text(cpp_code, encoding="utf-8")

    cxx_exe = tmp_path / "cxx_asan"
    cxx_comp = subprocess.run(
        [
            "g++",
            "-std=c++17",
            "-O1",
            "-fsanitize=address,undefined",
            "-fno-omit-frame-pointer",
            "-fno-strict-aliasing",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp),
            "-o",
            str(cxx_exe),
        ],
        capture_output=True,
        text=True,
    )
    assert cxx_comp.returncode == 0, f"{cxx_comp.stderr}\n{cpp_code}"

    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0")
    cxx_run = subprocess.run([str(cxx_exe)], capture_output=True, text=True, env=env)
    assert cxx_run.returncode == 0, cxx_run.stderr
    assert cxx_run.stdout == gf_run.stdout
