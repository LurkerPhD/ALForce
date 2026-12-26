"""Gap test: elemental procedure calls with lazy array-expression actuals must not take dangling f2c_arg pointers."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_elemental_call_with_lazy_expr_arg_does_not_dangle(tmp_path: Path) -> None:
    """Elemental call taking `pos + offset(:n)` must bind element value before f2c_arg()."""
    src = """\
module m_el_lazy
  implicit none
  type :: t_buf
    character(len=20) :: s
  end type t_buf
contains
  elemental function peek_ch(b, idx) result(ch)
    type(t_buf), intent(in) :: b
    integer, intent(in) :: idx
    character(len=1) :: ch
    if (idx >= 1 .and. idx <= len(b%s)) then
      ch = b%s(idx:idx)
    else
      ch = '?'
    end if
  end function peek_ch

  logical function check_date(b, pos)
    type(t_buf), intent(in) :: b
    integer, intent(in) :: pos
    integer, parameter :: offset(10) = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]
    character(len=1) :: chars(10)
    integer :: i
    chars = peek_ch(b, pos + offset(:10))
    check_date = .true.
    do i = 1, 10
      if (chars(i) /= b%s(pos + i - 1:pos + i - 1)) check_date = .false.
    end do
  end function check_date
end module m_el_lazy

program p_el_lazy
  use m_el_lazy
  implicit none
  type(t_buf) :: b
  b%s = 'xx2026-12-27yy'
  if (.not. check_date(b, 3)) error stop 1
  print '(A)', 'OK'
end program p_el_lazy
"""
    f_path = tmp_path / "el_lazy.f90"
    f_path.write_text(src, encoding="utf-8")

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    r_tr = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"), str(f_path), "-o", str(out_dir)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert r_tr.returncode == 0, f"transpile failed:\n{r_tr.stdout}\n{r_tr.stderr}"
    cpp_files = sorted(out_dir.rglob("*.cpp"))
    assert cpp_files, "no C++ files emitted"

    # Compile with -O2 -fsanitize=address,undefined to catch stack-use-after-scope
    # deterministically, plus verify plain -O2 output matches.
    for tag, extra in [("O2", []), ("asan", ["-fsanitize=address", "-fno-omit-frame-pointer"])]:
        exe = tmp_path / f"el_lazy_{tag}"
        r_cc = subprocess.run(
            [
                "g++",
                "-std=c++17",
                "-O2",
                "-fno-strict-aliasing",
                *extra,
                "-DF2C_ABI_GFORTRAN",
                "-DF2C_COMPILER_GFORTRAN",
                "-DF2C_FC_GFORTRAN",
                "-DF2C_NO_BLAS",
                f"-I{ROOT / 'src' / 'alforce'}",
                f"-I{out_dir}",
                *[str(p) for p in cpp_files],
                "-lm",
                "-o",
                str(exe),
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert r_cc.returncode == 0, f"g++ ({tag}) compile failed:\n{r_cc.stderr}"
        r_run = subprocess.run([str(exe)], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
        assert r_run.returncode == 0 and r_run.stdout.strip() == "OK", (
            f"run ({tag}) failed rc={r_run.returncode}\nstdout={r_run.stdout}\nstderr={r_run.stderr}"
        )
