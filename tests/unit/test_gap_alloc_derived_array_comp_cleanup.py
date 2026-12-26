"""Gap test: F2018 9.7.3.2 automatic deallocation of allocatable derived-type array component subcomponents."""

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


def test_allocatable_derived_array_component_subcomponents_deallocated(tmp_path: Path) -> None:
    """Deallocating/exiting scope of a derived type must recursively free allocatable derived-type array components."""
    src = """\
module m_nested_dt_arr_leak
  implicit none
  type :: t_inner
    real(8), allocatable :: buf(:)
  end type t_inner

  type :: t_outer
    type(t_inner), allocatable :: items(:)
  end type t_outer
contains
  subroutine run_once(n_items, n_elem, acc)
    integer, intent(in) :: n_items, n_elem
    real(8), intent(inout) :: acc
    type(t_outer) :: outer
    integer :: j
    allocate(outer%items(n_items))
    do j = 1, n_items
      allocate(outer%items(j)%buf(n_elem))
      outer%items(j)%buf = dble(j)
      outer%items(j)%buf(n_elem) = dble(j) * 0.5d0
      acc = acc + outer%items(j)%buf(1) + outer%items(j)%buf(n_elem)
    end do
  end subroutine run_once

  subroutine run_explicit_dealloc(n_items, n_elem, acc)
    integer, intent(in) :: n_items, n_elem
    real(8), intent(inout) :: acc
    type(t_outer), allocatable :: outer
    integer :: j
    allocate(outer)
    allocate(outer%items(n_items))
    do j = 1, n_items
      allocate(outer%items(j)%buf(n_elem))
      outer%items(j)%buf = dble(j)
      outer%items(j)%buf(n_elem) = dble(j) * 0.25d0
      acc = acc + outer%items(j)%buf(1) + outer%items(j)%buf(n_elem)
    end do
    deallocate(outer)
  end subroutine run_explicit_dealloc
end module m_nested_dt_arr_leak

program p_nested_dt_arr_leak
  use m_nested_dt_arr_leak
  implicit none
  integer :: i
  real(8) :: acc
  acc = 0.0d0
  ! Each iteration allocates 4 * 131072 * 8 = 4 MiB in run_once and 4 MiB in
  ! run_explicit_dealloc -> 480 MiB total across 60 iterations if leaked.
  do i = 1, 60
    call run_once(4, 131072, acc)
    call run_explicit_dealloc(4, 131072, acc)
  end do
  print '(F14.2)', acc
end program p_nested_dt_arr_leak
"""
    fort_out, cpp_out, fort_rss, cpp_rss = _transpile_compile_run(
        tmp_path, src, "nested_dt_arr_leak"
    )
    assert cpp_out == fort_out, f"output mismatch: fort={fort_out!r}, cpp={cpp_out!r}"
    # Bounded RSS: Fortran uses ~8-12 MiB; leaking all 60 iterations uses ~480 MiB.
    assert cpp_rss < max(fort_rss * 3.0, 48.0), (
        f"allocatable derived-type array component leaked: "
        f"cpp_rss={cpp_rss:.1f} MiB vs fort_rss={fort_rss:.1f} MiB"
    )
