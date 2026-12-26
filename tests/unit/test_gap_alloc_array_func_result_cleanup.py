"""Gap test: F2018 9.7.3.2(4) statement-end deallocation of ALLOCATABLE array function results."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _transpile_compile_run(tmp_path: Path, src: str, stem: str) -> tuple[str, str, float, float]:
    """Build & run gfortran reference and ALForce C++; return (fort_out, cpp_out, fort_rss_mib, cpp_rss_mib)."""
    f_path = tmp_path / f"{stem}.f90"
    f_path.write_text(src, encoding="utf-8")

    f_bin = tmp_path / f"{stem}_fort"
    r_fc = subprocess.run(
        ["gfortran", "-O2", f"-J{tmp_path}", str(f_path), "-o", str(f_bin)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_fc.returncode == 0, f"gfortran compile failed:\n{r_fc.stderr}"

    def _run_rss(bin_path: Path) -> tuple[str, float]:
        r = subprocess.run(
            ["/usr/bin/time", "-v", str(bin_path)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert r.returncode == 0, f"{bin_path.name} failed (rc={r.returncode}):\n{r.stderr}"
        rss_mib = -1.0
        for line in r.stderr.splitlines():
            if "Maximum resident set size (kbytes):" in line:
                rss_mib = int(line.split(":")[-1].strip()) / 1024.0
        return r.stdout.strip(), rss_mib

    fort_out, fort_rss = _run_rss(f_bin)

    out_dir = tmp_path / f"{stem}_cpp_out"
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

    c_bin = tmp_path / f"{stem}_cpp"
    r_cc = subprocess.run(
        [
            "g++",
            "-std=c++17",
            "-O2",
            "-fno-strict-aliasing",
            "-DF2C_ABI_GFORTRAN",
            "-DF2C_COMPILER_GFORTRAN",
            "-DF2C_FC_GFORTRAN",
            "-DF2C_NO_BLAS",
            f"-I{ROOT / 'src' / 'alforce'}",
            f"-I{out_dir}",
            *[str(p) for p in cpp_files],
            "-lm",
            "-o",
            str(c_bin),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert r_cc.returncode == 0, f"g++ compile failed:\n{r_cc.stderr}"

    cpp_out, cpp_rss = _run_rss(c_bin)
    return fort_out, cpp_out, fort_rss, cpp_rss


def test_allocatable_intrinsic_array_func_result_does_not_leak(tmp_path: Path) -> None:
    """Intrinsic ALLOCATABLE array function results must be freed at statement end."""
    src = """\
module m_alloc_ret_leak
  implicit none
contains
  function make_buf(n, seed) result(a)
    integer, intent(in) :: n, seed
    real(8), allocatable :: a(:)
    allocate(a(n))
    a = dble(seed)
    a(n) = dble(seed) * 2.0d0
  end function make_buf
end module m_alloc_ret_leak

program p_alloc_ret_leak
  use m_alloc_ret_leak
  implicit none
  integer :: i
  real(8) :: acc
  real(8), allocatable :: y(:)
  acc = 0.0d0
  do i = 1, 80
    y = make_buf(524288, i)
    acc = acc + y(1) + y(524288)
    acc = acc + sum(make_buf(262144, 1))
  end do
  print '(F14.1)', acc
end program p_alloc_ret_leak
"""
    fort_out, cpp_out, fort_rss, cpp_rss = _transpile_compile_run(tmp_path, src, "alloc_ret_leak")
    assert cpp_out == fort_out
    assert cpp_rss < 80.0, (
        f"ALLOCATABLE array function result leaked: C++ RSS={cpp_rss:.1f} MiB "
        f"(Fortran={fort_rss:.1f} MiB)"
    )


def test_allocatable_result_unallocated_and_pointer_distinction(tmp_path: Path) -> None:
    """Unallocated ALLOCATABLE results must not crash and POINTER results must not be freed."""
    src = """\
module m_alloc_vs_ptr
  implicit none
  integer, target :: shared_buf(5) = [10, 20, 30, 40, 50]
contains
  function get_ptr() result(p)
    integer, pointer :: p(:)
    p => shared_buf
  end function get_ptr

  function maybe_alloc(flag, val) result(a)
    logical, intent(in) :: flag
    integer, intent(in) :: val
    integer, allocatable :: a(:)
    if (flag) then
      allocate(a(4))
      a = val
    end if
  end function maybe_alloc

  subroutine inspect_opt(x, acc)
    integer, intent(in), optional :: x(:)
    integer, intent(inout) :: acc
    if (present(x)) then
      acc = acc + sum(x)
    else
      acc = acc + 1
    end if
  end subroutine inspect_opt
end module m_alloc_vs_ptr

program p_alloc_vs_ptr
  use m_alloc_vs_ptr
  implicit none
  integer :: i, total
  total = 0
  do i = 1, 12
    total = total + sum(get_ptr())
    call inspect_opt(maybe_alloc(mod(i, 3) == 0, i), total)
  end do
  print '(6I8)', total, shared_buf(1), shared_buf(2), shared_buf(3), shared_buf(4), shared_buf(5)
end program p_alloc_vs_ptr
"""
    fort_out, cpp_out, _, _ = _transpile_compile_run(tmp_path, src, "alloc_vs_ptr")
    assert cpp_out == fort_out


def test_allocatable_result_in_if_elseif_dowhile_and_derived(tmp_path: Path) -> None:
    """IF (with early RETURN), ELSE IF, DO WHILE, nested calls, and derived ALLOCATABLE array results."""
    src = """\
module m_alloc_ctrl
  implicit none
  type :: pair_t
    real(8) :: x, y
  end type pair_t
contains
  function make_vec(n, v) result(a)
    integer, intent(in) :: n
    real(8), intent(in) :: v
    real(8), allocatable :: a(:)
    allocate(a(n))
    a = v
  end function make_vec

  function scale_vec(x, f) result(b)
    real(8), intent(in) :: x(:)
    real(8), intent(in) :: f
    real(8), allocatable :: b(:)
    allocate(b(size(x)))
    b = x * f
  end function scale_vec

  function make_pairs(n, v) result(p)
    integer, intent(in) :: n
    real(8), intent(in) :: v
    type(pair_t), allocatable :: p(:)
    allocate(p(n))
    p%x = v
    p%y = v * 2.0d0
  end function make_pairs

  function check_early_return(k) result(r)
    integer, intent(in) :: k
    real(8) :: r
    if (sum(make_vec(262144, dble(k))) > 0.0d0) then
      r = dble(k)
      return
    end if
    r = -1.0d0
  end function check_early_return
end module m_alloc_ctrl

program p_alloc_ctrl
  use m_alloc_ctrl
  implicit none
  integer :: i, k
  real(8) :: acc
  type(pair_t), allocatable :: ps(:)
  acc = 0.0d0
  do i = 1, 50
    acc = acc + check_early_return(i)
    if (sum(make_vec(10, -1.0d0)) > 0.0d0) then
      acc = acc - 100.0d0
    else if (sum(scale_vec(make_vec(131072, dble(i)), 2.0d0)) > 0.0d0) then
      acc = acc + dble(i)
    end if
    ps = make_pairs(131072, dble(i))
    acc = acc + ps(1)%x + ps(131072)%y
  end do
  k = 40
  do while (sum(make_vec(262144, dble(k))) > 0.0d0)
    acc = acc + 1.0d0
    k = k - 1
  end do
  print '(F14.1)', acc
end program p_alloc_ctrl
"""
    fort_out, cpp_out, fort_rss, cpp_rss = _transpile_compile_run(tmp_path, src, "alloc_ctrl")
    assert cpp_out == fort_out
    assert cpp_rss < 80.0, (
        f"ALLOCATABLE control-flow/derived array results leaked: C++ RSS={cpp_rss:.1f} MiB "
        f"(Fortran={fort_rss:.1f} MiB)"
    )
