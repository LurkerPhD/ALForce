"""Regression test for guarded kind parameters in abstract interface procedures.

When an ``abstract interface`` function returns ``real(wp)`` where ``wp`` is
defined under ``#ifdef REAL32 / #elif REAL64 / #else``, ``interface_type_str_to_expr``
previously grabbed the first satisfiable ``param_value`` case (``REAL32 -> 4``)
and broke out of the loop, unconditionally typing the dummy procedure lambda as
``-> f2c_r4``.  Under the default (``REAL64`` / ``f2c_r8``) build, calling an
``f2c_r8`` callback through ``reinterpret_cast<f2c_r4(*)(...)>`` returned bit-
corrupted garbage/NaN (surfaced in bspline_fortran ``test_integrate``: all 14
``db1fqad`` integrals printed ``NaN`` and ran 162x slower).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

KINDS_SRC = """\
module kinds_m
  implicit none
#ifdef REAL32
  integer, parameter :: wp = 4
#elif defined(REAL64)
  integer, parameter :: wp = 8
#else
  integer, parameter :: wp = 8
#endif
end module kinds_m
"""

WORKER_SRC = """\
module worker_m
  use kinds_m, only: wp
  implicit none
  abstract interface
    function cb_import(x) result(r)
      import :: wp
      implicit none
      real(wp), intent(in) :: x
      real(wp) :: r
    end function cb_import
    function cb_use(x) result(r)
      use kinds_m, only: wp
      implicit none
      real(wp), intent(in) :: x
      real(wp) :: r
    end function cb_use
  end interface
contains
  subroutine eval_both(f1, f2, x, y1, y2)
    procedure(cb_import) :: f1
    procedure(cb_use) :: f2
    real(wp), intent(in) :: x
    real(wp), intent(out) :: y1, y2
    y1 = f1(x)
    y2 = f2(x)
  end subroutine eval_both
end module worker_m
"""

DRIVER_SRC = """\
program main
  use kinds_m, only: wp
  use worker_m, only: eval_both
  implicit none
  real(wp) :: x, y1, y2
  x = 3.0_wp
  call eval_both(sq, sq, x, y1, y2)
  if (abs(y1 - 9.0_wp) > 1.0e-5_wp) error stop 1
  if (abs(y2 - 9.0_wp) > 1.0e-5_wp) error stop 2
contains
  function sq(v) result(r)
    real(wp), intent(in) :: v
    real(wp) :: r
    r = v * v
  end function sq
end program main
"""


def test_abstract_interface_guarded_kind_return_type(tmp_path: Path) -> None:
    """Dummy procedure with #ifdef-guarded REAL(wp) return type must match active build kind."""
    src_dir = tmp_path / "src"
    out_dir = tmp_path / "out"
    src_dir.mkdir()
    out_dir.mkdir()

    src_paths: list[str] = []
    for name, content in (
        ("kinds_m.F90", KINDS_SRC),
        ("worker_m.F90", WORKER_SRC),
        ("driver.F90", DRIVER_SRC),
    ):
        p = src_dir / name
        p.write_text(content, encoding="utf-8")
        src_paths.append(str(p))

    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    r_tr = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"), *src_paths, "-o", str(out_dir)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert r_tr.returncode == 0, f"transpile failed:\n{r_tr.stdout}\n{r_tr.stderr}"
    cpp_files = sorted(out_dir.rglob("*.cpp"))
    assert len(cpp_files) == 3, cpp_files

    runtime_inc = ROOT / "src" / "alforce"
    for tag, extra in (("default", []), ("real64", ["-DREAL64"]), ("real32", ["-DREAL32"])):
        exe = tmp_path / f"prog_{tag}"
        r_cc = subprocess.run(
            [
                "g++", "-std=c++17", "-O2", "-fno-strict-aliasing",
                "-DF2C_ABI_GFORTRAN", "-DF2C_COMPILER_GFORTRAN", "-DF2C_FC_GFORTRAN",
                "-DF2C_NO_BLAS",
                f"-I{runtime_inc}", f"-I{out_dir}",
                *extra,
                *(str(f) for f in cpp_files),
                "-o", str(exe),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_cc.returncode == 0, f"compile ({tag}) failed:\n{r_cc.stderr}"
        r_run = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
        assert r_run.returncode == 0, f"run ({tag}) failed (rc={r_run.returncode}):\n{r_run.stderr}"
