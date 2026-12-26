"""Reproduction test for F2018 9.7.3.2 automatic deallocation of unsaved local
intrinsic ALLOCATABLE variables on procedure exit, early RETURN, and BLOCK exit.

Provenance:
  - benchmark/015-wannier90 (postw90/get_oper.F90 ``get_hh_r``: 77.4x peak RSS,
    16,831.6 MiB vs 217.5 MiB Fortran; valgrind 76.7 MiB definitely lost on
    example04_dos from ``hh_r_temp``, ``delhh_bar_a``, ``u_deg``)
  - benchmark/024-dftbplus (40.85x peak RSS, 15,917.1 MiB vs 389.6 MiB Fortran;
    1,335/1,636 local intrinsic ``f2c::array`` variables lack ``.deallocate()``)

``f2c::fortran_array``, ``f2c::scalar_ptr``, and ``f2c::fortran_char`` are
shared ABI descriptors with no C++ destructors.  Because
``emit_scope_exit_cleanup`` in ``src/alforce/lowering/bound_final.py`` skipped
all non-derived types (``IntrinsicTypeExpr``), every unsaved local intrinsic
``ALLOCATABLE`` leaked its heap allocation on every procedure exit / early
``RETURN`` / ``END BLOCK``.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _transpile_f90(tmp_path: Path, filename: str, source: str) -> tuple[str, Path]:
    src = tmp_path / filename
    src.write_text(source, encoding="utf-8")
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(
        ctx, {"step": "parse", "files": [parsed]}, fail_fast=False,
    )
    assert res.ok, list(res.diagnostics.errors())
    emitted = getattr(ctx, "_emitted", None) or {}
    assert emitted, "expected EmitPass to populate ctx._emitted"
    cpp_path = tmp_path / (Path(filename).stem + ".cpp")
    cpp_text = ""
    for src_key, pair in emitted.items():
        stem = Path(src_key).stem
        if pair.get("h"):
            (tmp_path / f"{stem}.h").write_text(pair["h"], encoding="utf-8")
        if pair.get("cpp"):
            cpp_path = tmp_path / f"{stem}.cpp"
            cpp_text = pair["cpp"]
            cpp_path.write_text(cpp_text, encoding="utf-8")
    assert cpp_text, "expected non-empty generated C++ source"
    return cpp_text, cpp_path


def _run_with_peak_rss_mib(exe: Path) -> tuple[str, float]:
    """Run *exe* in a fresh child process and return (stdout, child_peak_rss_mib)."""
    # Measure the single child's peak RSS via a small wrapper python process so
    # RUSAGE_CHILDREN reflects only this executable and not pytest itself.
    code = (
        "import resource, subprocess, sys; "
        "p = subprocess.run([sys.argv[1]], capture_output=True, text=True, check=True); "
        "rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024.0; "
        "sys.stdout.write(f'{rss:.3f}\\n'); sys.stdout.write(p.stdout)"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, str(exe)],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    first, _, rest = proc.stdout.partition("\n")
    return rest, float(first)


def test_local_intrinsic_allocatables_deallocate_without_leak(tmp_path: Path) -> None:
    source = """\
module m_alloc_cleanup
  implicit none
contains
  subroutine leak_normal(n, s)
    integer, intent(in) :: n
    real(8), intent(out) :: s
    real(8), allocatable :: buf(:)
    integer, allocatable :: sc
    character(len=:), allocatable :: txt
    character(len=8), allocatable :: carr(:)
    allocate(buf(n), sc, carr(4))
    buf = 1.0d0
    sc = 7
    txt = repeat('a', 4096)
    carr = 'ok'
    s = buf(1) + buf(n) + dble(sc) + dble(len(txt)) + dble(len_trim(carr(1)))
  end subroutine leak_normal

  subroutine leak_early_return_first_stmt(n, flag, s)
    integer, intent(in) :: n
    logical, intent(in) :: flag
    real(8), intent(out) :: s
    real(8), allocatable :: buf(:)
    if (flag) then
      allocate(buf(n))
      buf = 2.0d0
      s = buf(1) + buf(n)
      return
    end if
    s = 0.0d0
  end subroutine leak_early_return_first_stmt

  subroutine leak_char_deferred(n, s)
    integer, intent(in) :: n
    real(8), intent(out) :: s
    character(len=:), allocatable :: txt
    txt = repeat('a', n)
    s = dble(len(txt))
  end subroutine leak_char_deferred

  subroutine leak_block_exit(n, s)
    integer, intent(in) :: n
    real(8), intent(out) :: s
    block
      real(8), allocatable :: blk_buf(:)
      allocate(blk_buf(n))
      blk_buf = 3.0d0
      s = blk_buf(1) + blk_buf(n)
    end block
  end subroutine leak_block_exit

  subroutine keep_saved_alloc(val)
    integer, intent(out) :: val
    integer, allocatable, save :: kept(:)
    if (.not. allocated(kept)) then
      allocate(kept(4))
      kept = [10, 20, 30, 40]
    else
      kept(1) = kept(1) + 1
    end if
    val = kept(1) + kept(4)
  end subroutine keep_saved_alloc

  function make_alloc_result(n) result(r)
    integer, intent(in) :: n
    real(8), allocatable :: r(:)
    allocate(r(n))
    r = 5.0d0
  end function make_alloc_result

  subroutine transfer_move_alloc(n, dst)
    integer, intent(in) :: n
    real(8), allocatable, intent(out) :: dst(:)
    real(8), allocatable :: tmp(:)
    allocate(tmp(n))
    tmp = 9.0d0
    call move_alloc(tmp, dst)
  end subroutine transfer_move_alloc
end module m_alloc_cleanup

program test_cleanup
  use m_alloc_cleanup
  implicit none
  integer, parameter :: N = 131072  ! 1 MiB of real(8)
  integer :: i, kv1, kv2
  real(8) :: s1, s2, s3, s4, acc
  real(8), allocatable :: fres(:), moved(:)

  acc = 0.0d0
  do i = 1, 200
    call leak_normal(N, s1)
    call leak_early_return_first_stmt(N, .true., s2)
    call leak_block_exit(N, s3)
    call leak_char_deferred(1048576, s4)
    acc = acc + s1 + s2 + s3 + s4
  end do

  call keep_saved_alloc(kv1)
  call keep_saved_alloc(kv2)
  fres = make_alloc_result(16)
  call transfer_move_alloc(16, moved)

  write(*, '(F12.1,1X,I0,1X,I0,1X,F6.1,1X,F6.1)') acc, kv1, kv2, sum(fres), sum(moved)
end program test_cleanup
"""
    cpp_text, cpp_path = _transpile_f90(tmp_path, "local_alloc_cleanup.f90", source)

    # Compile and run Fortran reference
    fort_src = tmp_path / "local_alloc_cleanup.f90"
    fort_exe = tmp_path / "fort_exe"
    subprocess.run(
        ["gfortran", "-O2", "-J", str(tmp_path), str(fort_src), "-o", str(fort_exe)],
        cwd=str(tmp_path),
        check=True,
        capture_output=True,
        text=True,
    )
    fort_out, fort_rss = _run_with_peak_rss_mib(fort_exe)

    # Compile and run generated C++
    cpp_exe = tmp_path / "cpp_exe"
    runtime_inc = _REPO_ROOT / "src" / "alforce"
    subprocess.run(
        [
            "g++", "-O2", "-std=c++17", "-fno-strict-aliasing",
            "-DF2C_COMPILER_GFORTRAN", "-DF2C_ABI_GFORTRAN",
            "-DF2C_FC_GFORTRAN", "-DF2C_NO_BLAS",
            f"-I{runtime_inc}", f"-I{tmp_path}",
            str(cpp_path), "-o", str(cpp_exe),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    cpp_out, cpp_rss = _run_with_peak_rss_mib(cpp_exe)

    assert cpp_out.strip() == fort_out.strip(), f"stdout mismatch: {cpp_out!r} vs {fort_out!r}"
    # 200 iterations x 3 x 1 MiB = 600 MiB if leaked; with proper deallocation
    # peak RSS stays near Fortran's (~5-15 MiB), well under 64 MiB.
    assert cpp_rss < 64.0, (
        f"Unsaved local intrinsic ALLOCATABLE leaked: C++ peak RSS={cpp_rss:.1f} MiB "
        f"(Fortran={fort_rss:.1f} MiB); generated C++ deallocate count="
        f"{cpp_text.count('.deallocate()')}"
    )
