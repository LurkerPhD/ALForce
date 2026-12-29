"""Non-constant explicit-shape arrays must keep their rank under guarded INPUT_MISSING scopes.

Provenance:
  - ``build_openfast`` (``benchmark/032-openfast/openfast``, stem ``FAST_Prog``):
    ``modules/hydrodyn/src/HydroDyn.f90`` (in ``FAST_Prog.f90``'s transitive
    ``USE`` closure via ``FAST_Subs`` / ``FAST_Funcs`` -> ``HydroDyn``) has a
    guarded unresolved ``USE`` block at lines 38-41:

        #ifdef USE_FIT
           USE FIT_MODULES
           USE FIT_Types
        #endif

    which records ``USE_FIT`` as an ``INPUT_MISSING`` invalid subdomain on the
    module scope.  In ``HydroDyn_CalcOutput`` (line 1439), automatic local
    arrays are declared with a non-constant explicit-shape bound:

        REAL(ReKi) :: q(p%NDOF), qdot(p%NDOF), qdotsq(p%NDOF), qdotdot(p%NDOF)

    and used in ``MATMUL`` calls (lines 1545-1547) inside an ``IF`` construct
    that contains ``#ifdef USE_FIT / ELSE IF (p%PotMod == 2) THEN ... #endif``
    (lines 1495-1759), so the parser splits the ``IF`` into two guarded
    alternatives (``USE_FIT`` and ``~USE_FIT``).

  - Root cause:
    In ``src/alforce/passes/_solve_decls.py`` (``_eval_dim_bound_cases``),
    when evaluating a non-constant explicit-shape bound in a procedure scope,
    ``eff_cov`` unions ``cov`` with ``_scope_invalid_guard(arm.scope_id)``
    (``USE_FIT``), so ``remaining = active_g & ~eff_cov`` strips ``USE_FIT``
    out of the resulting ``ShapeSpec`` guard (leaving ``q``'s shape covered
    only by ``~USE_FIT``).  By contrast, ``ALLOCATABLE`` arrays (e.g.
    ``p%AddCLin``, ``RRg2b``) take the ``deferred`` path and keep guard
    ``TRUE``.  When ``_solve_expr`` / ``_solve_call`` then analyzes the
    ``USE_FIT`` alternative of the split ``IF`` construct,
    ``entity_rank_under_guard(q, USE_FIT)`` sees ``USE_FIT & ~USE_FIT = FALSE``
    and returns rank ``0``, emitting fatal ``E_TYPE`` / ``E_CONFLICT``:
    ``invalid ranks (2, 0) for MATMUL`` (or ``(0, 0)`` when both operands are
    non-constant explicit-shape arrays).  ``HydroDyn.f90`` is refused, which
    cascades through ``SemanticSealPass`` to drop ``HydroDyn_*``, ``FAST_*``,
    and ``FAST_Prog``.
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

_HYDRODYN_LIKE_SRC = """\
module m_hd_types
  implicit none
  type :: hd_param_t
    integer :: ndof = 0
    real, allocatable :: add_c(:, :, :)
  end type hd_param_t
end module m_hd_types

module m_hd_calc
  use m_hd_types
#ifdef USE_FIT
  use fit_missing_modules
  use fit_missing_types
#endif
  implicit none
  private
  public :: hd_calc_output
contains
  subroutine hd_calc_output(p, pot_mod, out_force)
    type(hd_param_t), intent(in) :: p
    integer, intent(in) :: pot_mod
    real, intent(out) :: out_force(p%ndof)
#ifdef USE_FIT
    type(fit_missing_t) :: fit_state
#endif
    real :: q(p%ndof)
    real, allocatable :: rot(:, :)

    allocate(rot(p%ndof, p%ndof))
    rot = 0.0
    rot(1, 1) = 1.0
    rot(2, 2) = 1.0
    q(1) = 2.0
    q(2) = 3.0

    if (pot_mod == 1) then
      out_force = matmul(p%add_c(:, :, 1), q) + matmul(rot, q)
#ifdef USE_FIT
    else if (pot_mod == 2) then
      out_force = 0.0
#endif
    else
      out_force = -1.0
    end if

    deallocate(rot)
  end subroutine hd_calc_output
end module m_hd_calc

program p_hd_calc
  use m_hd_types
  use m_hd_calc
  implicit none
  type(hd_param_t) :: p
  real :: res(2)

  p%ndof = 2
  allocate(p%add_c(2, 2, 1))
  p%add_c(1, 1, 1) = 4.0
  p%add_c(1, 2, 1) = 1.0
  p%add_c(2, 1, 1) = 2.0
  p%add_c(2, 2, 1) = 5.0

  call hd_calc_output(p, 1, res)
  print '(a,i0,a,i0)', 'R1=', nint(res(1)), ' R2=', nint(res(2))
end program p_hd_calc
"""

_EXPLICIT_SHAPE_PAIR_SRC = """\
module m_explicit_shape_guarded
#ifdef USE_FIT
  use fit_missing_mod
#endif
  implicit none
  private
  public :: eval_matvec
contains
  subroutine eval_matvec(n, mode, mat, out_vec)
    integer, intent(in) :: n, mode
    real, intent(in) :: mat(n, n)
    real, intent(out) :: out_vec(n)
    real :: vec(n)

    vec(1) = 3.0
    vec(2) = 4.0

    if (mode == 1) then
      out_vec = matmul(mat, vec)
#ifdef USE_FIT
    else if (mode == 2) then
      out_vec = 0.0
#endif
    else
      out_vec = -1.0
    end if
  end subroutine eval_matvec
end module m_explicit_shape_guarded

program p_explicit_shape_guarded
  use m_explicit_shape_guarded
  implicit none
  real :: a(2, 2), y(2)

  a(1, 1) = 2.0
  a(1, 2) = 1.0
  a(2, 1) = 0.0
  a(2, 2) = 3.0

  call eval_matvec(2, 1, a, y)
  print '(a,i0,a,i0)', 'Y1=', nint(y(1)), ' Y2=', nint(y(2))
end program p_explicit_shape_guarded
"""

_UNGUARDED_INVALID_MATMUL_SRC = """\
module m_bad_matmul
  implicit none
contains
  subroutine bad_calc(a, s, out_vec)
    real, intent(in) :: a(2, 2)
    real, intent(in) :: s
    real, intent(out) :: out_vec(2)
    out_vec = matmul(a, s)
  end subroutine bad_calc
end module m_bad_matmul
"""


def _make_ctx() -> PassContext:
    return PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })


def _check_gfortran_run(
    tmp_path: Path, src: Path, extra_flags: list[str] | None = None,
) -> str:
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required for reference validation")
    ref_dir = tmp_path / f"fref_{src.stem}"
    ref_dir.mkdir(parents=True, exist_ok=True)
    exe = ref_dir / f"{src.stem}_fbin"
    cmd = [gfortran, f"-I{ref_dir}", f"-J{ref_dir}"]
    if extra_flags:
        cmd.extend(extra_flags)
    cmd.extend([str(src), "-o", str(exe)])
    subprocess.run(cmd, cwd=ref_dir, check=True)
    run = subprocess.run([str(exe)], cwd=ref_dir, capture_output=True, text=True, check=True)
    assert run.stderr == "", f"unexpected Fortran stderr:\n{run.stderr}"
    return run.stdout.strip()


def _transpile_compile_and_run(
    tmp_path: Path,
    filename: str,
    source: str,
    *,
    flags: dict[str, object] | None = None,
    gfortran_flags: list[str] | None = None,
) -> tuple[str, str]:
    src = tmp_path / filename
    src.write_text(source, encoding="utf-8")
    f_out = _check_gfortran_run(tmp_path, src, extra_flags=gfortran_flags)

    parsed = parse_source_file(src, include_dirs=[str(tmp_path)], flags=flags)
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = _make_ctx()
    if flags is not None:
        ctx.file_flags = {str(parsed["id"]): FileCompileFlags.from_dict(flags)}
    res = create_full_pipeline().run(
        ctx,
        {"step": "parse", "files": [parsed]},
        fail_fast=False,
    )
    assert res.ok, list(res.diagnostics.errors())

    emitted = ctx._emitted.get(str(src))
    assert emitted is not None, f"no emitted C++ for {src}"

    gxx = shutil.which("g++")
    if gxx is None:
        pytest.skip("g++ is required for C++ compile/run verification")

    out_dir = tmp_path / f"cpp_{src.stem}"
    out_dir.mkdir(parents=True, exist_ok=True)
    cpp_path = out_dir / f"{src.stem}.cpp"
    hdr_path = out_dir / f"{src.stem}.h"
    cpp_path.write_text(emitted["cpp"], encoding="utf-8")
    hdr_path.write_text(emitted["h"], encoding="utf-8")

    exe_path = out_dir / f"{src.stem}_bin"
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
            str(cpp_path),
            "-lm",
            "-o",
            str(exe_path),
        ],
        cwd=out_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert comp.returncode == 0, f"g++ compile failed:\n{comp.stderr}\n{emitted['cpp']}"

    run = subprocess.run(
        [str(exe_path)],
        cwd=out_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, f"binary failed (rc={run.returncode}):\n{run.stderr}"
    assert run.stderr == "", f"unexpected stderr:\n{run.stderr}"
    return f_out, run.stdout.strip()


def test_automatic_array_matmul_in_guarded_if_with_missing_use(tmp_path: Path) -> None:
    """Automatic array q(p%ndof) must keep rank 1 inside guarded IF when module has guarded missing USE."""
    f_out, cpp_out = _transpile_compile_and_run(
        tmp_path,
        "hd_calc_like.f90",
        _HYDRODYN_LIKE_SRC,
        flags={"compiler": "gfortran", "cpp": True},
        gfortran_flags=["-cpp"],
    )
    assert f_out == "R1=13 R2=22"
    assert cpp_out == f_out


def test_explicit_shape_dummy_and_local_matmul_in_guarded_if_with_missing_use(
    tmp_path: Path,
) -> None:
    """Both explicit-shape dummy and local arrays must keep their ranks under guarded missing USE."""
    f_out, cpp_out = _transpile_compile_and_run(
        tmp_path,
        "explicit_shape_guarded.f90",
        _EXPLICIT_SHAPE_PAIR_SRC,
        flags={"compiler": "gfortran", "cpp": True},
        gfortran_flags=["-cpp"],
    )
    assert f_out == "Y1=10 Y2=12"
    assert cpp_out == f_out


def test_unguarded_invalid_matmul_ranks_still_fails(tmp_path: Path) -> None:
    """Genuine rank-(2, 0) MATMUL must continue to be rejected."""
    src = tmp_path / "bad_matmul.f90"
    src.write_text(_UNGUARDED_INVALID_MATMUL_SRC, encoding="utf-8")
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = _make_ctx()
    res = create_full_pipeline().run(
        ctx,
        {"step": "parse", "files": [parsed]},
        fail_fast=False,
    )
    assert not res.ok
    msgs = [d.message for d in res.diagnostics.errors()]
    assert any("invalid ranks (2, 0) for MATMUL" in m for m in msgs), msgs
