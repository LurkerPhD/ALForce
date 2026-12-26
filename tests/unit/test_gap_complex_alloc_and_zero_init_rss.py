"""Gap tests: large ALLOCATE of COMPLEX arrays and ALLOCATE+zero-assign RSS parity with gfortran."""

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


def test_complex_allocatable_resize_does_not_fault_untouched_pages(tmp_path: Path) -> None:
    """ALLOCATE of a large COMPLEX(8) array must not touch untouched pages (dftbplus broydenmixer pattern)."""
    src = """\
program p_complex_alloc_rss
  implicit none
  complex(8), allocatable :: df(:,:), uu(:,:)
  integer :: i
  ! 2 * 100000 * 100 * 16 bytes = 320 MiB virtual, but only col 1 is used (~3.2 MiB).
  allocate(df(100000, 100))
  allocate(uu(100000, 100))
  do i = 1, 100000
    df(i, 1) = cmplx(dble(i), -dble(i), kind=8)
    uu(i, 1) = cmplx(dble(i) * 0.5d0, 1.0d0, kind=8)
  end do
  print '(2F14.1)', real(df(100000, 1) + uu(100000, 1)), aimag(df(100000, 1) + uu(100000, 1))
end program p_complex_alloc_rss
"""
    fort_out, cpp_out, fort_rss, cpp_rss = _transpile_compile_run(
        tmp_path, src, "complex_alloc_rss"
    )
    assert cpp_out == fort_out, f"output mismatch: fort={fort_out!r}, cpp={cpp_out!r}"
    assert cpp_rss < max(fort_rss * 3.0, 32.0), (
        f"COMPLEX ALLOCATE touched untouched pages: "
        f"cpp_rss={cpp_rss:.1f} MiB vs fort_rss={fort_rss:.1f} MiB"
    )


def test_allocate_followed_by_zero_assign_uses_zero_pages(tmp_path: Path) -> None:
    """ALLOCATE followed by whole-array zero assignment must stay demand-paged like gfortran (njoy2016 rpxlc12 pattern)."""
    src = """\
program p_alloc_zero_rss
  implicit none
  real(8), allocatable :: sens(:,:,:), cov(:,:)
  integer :: i
  ! sens: 4 * 5000 * 1500 * 8 = 240 MiB; cov: 5000 * 5000 * 8 = 200 MiB (440 MiB total).
  allocate(sens(4, 5000, 1500))
  allocate(cov(5000, 5000))
  sens = 0.0
  cov = 0.0
  do i = 1, 100
    sens(1, i, 1) = dble(i)
    cov(i, 1) = dble(i) * 2.0d0
  end do
  print '(2F14.1)', sum(sens(1, 1:100, 1)) + sens(4, 5000, 1500), sum(cov(1:100, 1)) + cov(5000, 5000)
end program p_alloc_zero_rss
"""
    fort_out, cpp_out, fort_rss, cpp_rss = _transpile_compile_run(
        tmp_path, src, "alloc_zero_rss"
    )
    assert cpp_out == fort_out, f"output mismatch: fort={fort_out!r}, cpp={cpp_out!r}"
    assert cpp_rss < max(fort_rss * 3.0, 32.0), (
        f"ALLOCATE + zero-assign faulted untouched pages: "
        f"cpp_rss={cpp_rss:.1f} MiB vs fort_rss={fort_rss:.1f} MiB"
    )
