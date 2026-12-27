"""Generic resolution must use per-file default widths instead of global widths.

Provenance:
  - ``build_openfast`` (``benchmark/032-openfast/openfast``, stem ``WaveTank``):
    ``modules/seastate/src/Waves.f90:1855, 1890`` (the sole root failing file in
    ``WaveTank.f90``'s transitive ``USE`` closure via ``SeaState_C_Binding`` ->
    ``SeaState`` -> ``Waves``) calls the generic interface ``EqualRealNos`` from
    ``NWTC_Num.f90`` (overloading ``EqualRealNos4(REAL(4), REAL(4))`` and
    ``EqualRealNos8(REAL(8), REAL(8))``) with:

      ``EqualRealNos(REAL(NStepWave2/WaveNDir), REAL(NStepWave2)/REAL(WaveNDir))``

    Under OpenFAST's per-file compile flags (``-fdefault-real-8``, i.e.
    ``file_flags[fid].real_width == 8`` while the global ``PassContext`` stays at
    ``real_width == 4``):
      1. ``REAL(int_expr)`` without a ``KIND`` argument produces
         ``IntrinsicTypeExpr(REAL, DefaultKind)``.
      2. ``REAL(a) / REAL(b)`` runs ``promote_numeric(..., eff_rw=8)``, producing
         ``IntrinsicTypeExpr(REAL, ExplicitKind(8))``.
      3. ``SemanticBuilder.resolve_generic_specific``
         (``src/alforce/hir/semantic_builder.py:4144-4150``) computes effective
         widths for ``DefaultKind`` using global ``self.real_width`` /
         ``self.int_width`` (4) instead of ``self.file_compile_options(file_id)``
         (8). Consequently, argument 1 has width 4 while argument 2 has width 8,
         matching neither the 4-byte nor the 8-byte specific procedure and
         emitting fatal ``E_UNBOUND`` / ``E_CONFLICT`` ("function 'EqualRealNos'
         has no known result type"), which cascades through ``SemanticSealPass``
         to drop ``SeaState*``, ``AeroDyn_Inflow_C_Binding``, and ``WaveTank``.
      4. When all actuals remain ``DefaultKind`` (plain ``REAL`` or ``INTEGER``
         variables under per-file ``real_width=8`` / ``int_width=8``), the same
         bug silently dispatches to the 4-byte specific instead of the 8-byte
         specific.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from alforce.compile_commands import FileCompileFlags
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INCLUDE = REPO_ROOT / "src" / "alforce"

_MIXED_REAL8_SRC = """\
module m_eq_reals
  implicit none
  interface equal_reals
    module procedure eq4, eq8
  end interface
contains
  integer function eq4(a, b)
    real(4), intent(in) :: a, b
    if (abs(a - b) < 1.0e-5_4) then
      eq4 = 4
    else
      eq4 = -4
    end if
  end function eq4

  integer function eq8(a, b)
    real(8), intent(in) :: a, b
    if (abs(a - b) < 1.0e-12_8) then
      eq8 = 8
    else
      eq8 = -8
    end if
  end function eq8
end module m_eq_reals

program p_mixed_real8
  use m_eq_reals
  implicit none
  integer :: n_div, n_rem, denom
  n_div = 12
  n_rem = 13
  denom = 3
  print '(a,i0)', 'EXACT=', equal_reals(real(n_div / denom), real(n_div) / real(denom))
  print '(a,i0)', 'INEXACT=', equal_reals(real(n_rem / denom), real(n_rem) / real(denom))
end program p_mixed_real8
"""

_DEFAULT_WIDTH_DISPATCH_SRC = """\
module m_width_dispatch
  implicit none
  interface pick_real
    module procedure pick_r4, pick_r8
  end interface
  interface pick_int
    module procedure pick_i4, pick_i8
  end interface
  interface tag_real
    module procedure tag_r4, tag_r8
  end interface
contains
  integer(4) function pick_r4(val)
    real(4), intent(in) :: val
    pick_r4 = 4_4 + int(val * 0.0_4, 4)
  end function pick_r4

  integer(4) function pick_r8(val)
    real(8), intent(in) :: val
    pick_r8 = 8_4 + int(val * 0.0_8, 4)
  end function pick_r8

  integer(4) function pick_i4(val)
    integer(4), intent(in) :: val
    pick_i4 = 4_4 + int(val * 0_4, 4)
  end function pick_i4

  integer(4) function pick_i8(val)
    integer(8), intent(in) :: val
    pick_i8 = 8_4 + int(val * 0_8, 4)
  end function pick_i8

  subroutine tag_r4(val, out_tag)
    real(4), intent(in) :: val
    integer(4), intent(out) :: out_tag
    out_tag = 40_4 + int(val * 0.0_4, 4)
  end subroutine tag_r4

  subroutine tag_r8(val, out_tag)
    real(8), intent(in) :: val
    integer(4), intent(out) :: out_tag
    out_tag = 80_4 + int(val * 0.0_8, 4)
  end subroutine tag_r8
end module m_width_dispatch

program p_width_dispatch
  use m_width_dispatch
  implicit none
  real :: rx
  integer :: ix
  integer(4) :: sub_tag
  rx = 1.5
  ix = 7
  call tag_real(rx, sub_tag)
  print '(a,i0)', 'REAL_FN=', pick_real(rx)
  print '(a,i0)', 'INT_FN=', pick_int(ix)
  print '(a,i0)', 'REAL_SUB=', sub_tag
end program p_width_dispatch
"""

_CROSS_NUM_SRC = """\
module m_cross_num
  implicit none
  private
  public :: equal_real_nos
  interface equal_real_nos
    module procedure equal_real_nos4, equal_real_nos8
  end interface
contains
  logical function equal_real_nos4(a, b)
    real(4), intent(in) :: a, b
    equal_real_nos4 = abs(a - b) < 1.0e-5_4
  end function equal_real_nos4

  logical function equal_real_nos8(a, b)
    real(8), intent(in) :: a, b
    equal_real_nos8 = abs(a - b) < 1.0e-12_8
  end function equal_real_nos8
end module m_cross_num
"""

_CROSS_WAVES_SRC = """\
module m_cross_waves
  use m_cross_num, only: equal_real_nos
  implicit none
  private
  public :: find_valid_ndir
contains
  integer function find_valid_ndir(nstep, ndir_in) result(ndir)
    integer, intent(in) :: nstep, ndir_in
    ndir = ndir_in
    do while (.not. equal_real_nos(real(nstep / ndir), real(nstep) / real(ndir)))
      ndir = ndir + 2
      if (ndir > nstep) exit
    end do
  end function find_valid_ndir
end module m_cross_waves
"""

_CROSS_DRIVER_SRC = """\
program p_cross_driver
  use m_cross_waves, only: find_valid_ndir
  implicit none
  print '(a,i0)', 'NDIR1=', find_valid_ndir(15, 3)
  print '(a,i0)', 'NDIR2=', find_valid_ndir(21, 5)
end program p_cross_driver
"""


def _make_global_default_ctx() -> PassContext:
    return PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })


def _parse_kv_output(stdout: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for line in stdout.splitlines():
        if "=" in line:
            key, val = line.split("=", 1)
            parsed[key.strip()] = val.strip()
    return parsed


def _compile_and_run_gfortran(
    tmp_path: Path,
    src_paths: list[Path],
    extra_flags: list[str],
) -> dict[str, str]:
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required for reference verification")
    fort_dir = tmp_path / "fort_ref"
    fort_dir.mkdir(parents=True, exist_ok=True)
    exe_path = fort_dir / "fort_bin"
    cmd = [
        gfortran,
        f"-I{fort_dir}",
        f"-J{fort_dir}",
        *extra_flags,
        *[str(p) for p in src_paths],
        "-o",
        str(exe_path),
    ]
    comp = subprocess.run(cmd, cwd=fort_dir, capture_output=True, text=True, check=False)
    assert comp.returncode == 0, f"gfortran compile failed:\n{comp.stderr}"
    run = subprocess.run([str(exe_path)], cwd=fort_dir, capture_output=True, text=True, check=False)
    assert run.returncode == 0, f"gfortran binary failed (rc={run.returncode}):\n{run.stderr}"
    assert run.stderr == "", f"unexpected gfortran stderr:\n{run.stderr}"
    return _parse_kv_output(run.stdout)


def _transpile_compile_and_run(
    tmp_path: Path,
    file_specs: list[tuple[str, str]],
    *,
    per_file_flags: dict[str, object],
    gfortran_flags: list[str],
) -> tuple[dict[str, str], dict[str, str]]:
    src_paths: list[Path] = []
    for filename, source in file_specs:
        src = tmp_path / filename
        src.write_text(source, encoding="utf-8")
        src_paths.append(src)

    ref_out = _compile_and_run_gfortran(tmp_path, src_paths, gfortran_flags)

    parsed_files = [
        parse_source_file(src, include_dirs=[str(tmp_path)], flags=per_file_flags)
        for src in src_paths
    ]
    for parsed in parsed_files:
        assert parsed["status"] == "ok", parsed.get("errors")

    ctx = _make_global_default_ctx()
    ctx.file_flags = {
        str(parsed["id"]): FileCompileFlags.from_dict(per_file_flags)
        for parsed in parsed_files
    }
    res = create_full_pipeline().run(
        ctx,
        {"step": "parse", "files": parsed_files},
        fail_fast=False,
    )
    assert res.ok, list(res.diagnostics.errors())

    gxx = shutil.which("g++")
    if gxx is None:
        pytest.skip("g++ is required for C++ compile/run verification")

    out_dir = tmp_path / "cpp_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    cpp_paths: list[Path] = []
    for src in src_paths:
        emitted = ctx._emitted.get(str(src))
        assert emitted is not None, f"no emitted C++ for {src}"
        cpp_path = out_dir / f"{src.stem}.cpp"
        hdr_path = out_dir / f"{src.stem}.h"
        cpp_path.write_text(emitted["cpp"], encoding="utf-8")
        hdr_path.write_text(emitted["h"], encoding="utf-8")
        cpp_paths.append(cpp_path)

    exe_path = out_dir / "cpp_bin"
    comp = subprocess.run(
        [
            gxx,
            "-std=c++17",
            "-fno-strict-aliasing",
            "-DF2C_ABI_GFORTRAN",
            "-DF2C_COMPILER_GFORTRAN",
            "-DF2C_FC_GFORTRAN",
            "-DF2C_NO_BLAS",
            f"-I{RUNTIME_INCLUDE}",
            f"-I{out_dir}",
            *[str(p) for p in cpp_paths],
            "-lm",
            "-o",
            str(exe_path),
        ],
        cwd=out_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert comp.returncode == 0, f"g++ compile failed:\n{comp.stderr}"

    run = subprocess.run([str(exe_path)], cwd=out_dir, capture_output=True, text=True, check=False)
    assert run.returncode == 0, f"C++ binary failed (rc={run.returncode}):\n{run.stderr}"
    assert run.stderr == "", f"unexpected C++ stderr:\n{run.stderr}"
    return ref_out, _parse_kv_output(run.stdout)


def test_generic_mixed_default_and_promoted_real8(tmp_path: Path) -> None:
    """REAL(n/d) (DefaultKind) paired with REAL(n)/REAL(d) (promoted REAL(8)) must resolve to eq8."""
    ref_out, cpp_out = _transpile_compile_and_run(
        tmp_path,
        [("mixed_real8.f90", _MIXED_REAL8_SRC)],
        per_file_flags={"compiler": "gfortran", "int_width": 4, "real_width": 8},
        gfortran_flags=["-fdefault-real-8"],
    )
    assert ref_out == {"EXACT": "8", "INEXACT": "-8"}
    assert cpp_out == ref_out


def test_generic_default_real_and_int_dispatch_per_file_widths(tmp_path: Path) -> None:
    """Default REAL/INTEGER actuals must dispatch to 8-byte specifics under per-file width=8."""
    ref_out, cpp_out = _transpile_compile_and_run(
        tmp_path,
        [("width_dispatch.f90", _DEFAULT_WIDTH_DISPATCH_SRC)],
        per_file_flags={"compiler": "gfortran", "int_width": 8, "real_width": 8},
        gfortran_flags=["-fdefault-integer-8", "-fdefault-real-8"],
    )
    assert ref_out == {"REAL_FN": "8", "INT_FN": "8", "REAL_SUB": "80"}
    assert cpp_out == ref_out


def test_generic_cross_file_per_file_real8_closure(tmp_path: Path) -> None:
    """Cross-file USE closure calling generic equal_real_nos under per-file real_width=8."""
    ref_out, cpp_out = _transpile_compile_and_run(
        tmp_path,
        [
            ("m_cross_num.f90", _CROSS_NUM_SRC),
            ("m_cross_waves.f90", _CROSS_WAVES_SRC),
            ("p_cross_driver.f90", _CROSS_DRIVER_SRC),
        ],
        per_file_flags={"compiler": "gfortran", "int_width": 4, "real_width": 8},
        gfortran_flags=["-fdefault-real-8"],
    )
    assert ref_out == {"NDIR1": "3", "NDIR2": "7"}
    assert cpp_out == ref_out
