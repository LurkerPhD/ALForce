"""Unguarded CALL to a single-branch `#ifdef`/`#else` module subroutine must seal and lower.

Provenance:
  - ``build_openfast`` (``benchmark/032-openfast/openfast``, stem ``WaveTank``):
    ``WaveTank.f90`` depends on ``NWTC_Library.f90`` -> ``ModMesh_Mapping.f90``.
    ``modules/nwtc-library/src/ModMesh_Mapping.f90:516`` and ``:3391`` issue
    unguarded calls::

      CALL Transfer_Motions_Line2_to_Point( Src, Dest, MeshMap, ErrStat2, ErrMsg2 )

    while ``Transfer_Motions_Line2_to_Point`` is only defined in the ``#else``
    branch of ``#ifdef __NEW_LINE2_TO_POINT_MOTION_TRANSFER`` (lines 832–1218;
    the ``#ifdef`` branch is commented out and defines no procedure).

  - Root cause:
    ``OperationPlanPass`` (``src/alforce/passes/operation_plan.py``) constructs
    ``CallPlan.variant`` and ``CallPlan.argument_slots`` over ``call.guard``
    (``TRUE``), whereas the sole resolved callee's ``procedure.result.cases``
    and ``procedure.formal_slots`` only cover ``!defined(M)``. Both
    ``variant.missing`` and ``argument_slots[i].missing`` therefore equal
    ``defined(M)``, and no ``InvalidSubdomainRecord`` is recorded for that
    uncovered call subdomain. ``BoundValidationPass``
    (``src/alforce/passes/bound_validation.py:627``) then raises::

      error[E_BOUND]: incomplete or conflicting plan PlanID(..., kind=<OperationKind.CALL: 'call'>, family=<PlanFamily.CALL: 'call'>)

    aborting the entire 292-file OpenFAST batch with 0 generated C++ files.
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

_ELSE_ONLY_SUB_SRC = """\
module m_else_only_sub
  implicit none
contains
  subroutine caller(x, y)
    integer, intent(in) :: x
    integer, intent(out) :: y
    call helper(x, y)
  end subroutine caller

#ifdef __ALT_TRANSFER_IMPL
  ! Alternative implementation disabled/commented out:
  ! subroutine helper(a, b)
  !   ...
  ! end subroutine helper
#else
  subroutine helper(a, b)
    integer, intent(in) :: a
    integer, intent(out) :: b
    b = a * 3 + 2
  end subroutine helper
#endif
end module m_else_only_sub

program p_else_only_sub
  use m_else_only_sub
  implicit none
  integer :: out_val
  call caller(7, out_val)
  print '(a,i0)', 'OUT=', out_val
end program p_else_only_sub
"""

_ELSE_ONLY_MULTI_CALL_DERIVED_SRC = """\
module m_else_only_mesh
  implicit none
  type :: box_t
    integer :: val = 0
  end type box_t
contains
  subroutine transfer_a(src, dst, stat)
    type(box_t), intent(in) :: src
    type(box_t), intent(inout) :: dst
    integer, intent(out) :: stat
    call transfer_impl(src, dst, stat)
  end subroutine transfer_a

  subroutine transfer_b(src, dst, stat)
    type(box_t), intent(in) :: src
    type(box_t), intent(inout) :: dst
    integer, intent(out) :: stat
    call transfer_impl(src, dst, stat)
  end subroutine transfer_b

#ifdef __NEW_TRANSFER_IMPL
  ! Commented-out alternative branch with no procedure definition
#else
  subroutine transfer_impl(src, dst, stat)
    type(box_t), intent(in) :: src
    type(box_t), intent(inout) :: dst
    integer, intent(out) :: stat
    dst%val = dst%val + src%val
    stat = 0
  end subroutine transfer_impl
#endif
end module m_else_only_mesh

program p_else_only_mesh
  use m_else_only_mesh
  implicit none
  type(box_t) :: s, d
  integer :: st1, st2
  s%val = 11
  d%val = 4
  call transfer_a(s, d, st1)
  call transfer_b(s, d, st2)
  print '(a,i0)', 'VAL=', d%val
  print '(a,i0)', 'ST=', st1 + st2
end program p_else_only_mesh
"""


def _make_ctx() -> PassContext:
    return PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })


def _check_gfortran_syntax(
    tmp_path: Path, src: Path, extra_flags: list[str] | None = None,
) -> None:
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required for syntax validation")
    mod_dir = tmp_path / "mods"
    mod_dir.mkdir(parents=True, exist_ok=True)
    cmd = [gfortran, "-fsyntax-only", f"-I{mod_dir}", f"-J{mod_dir}"]
    if extra_flags:
        cmd.extend(extra_flags)
    cmd.append(str(src))
    subprocess.run(cmd, check=True)


def _transpile_compile_and_run(
    tmp_path: Path,
    filename: str,
    source: str,
    *,
    flags: dict[str, object] | None = None,
    gfortran_flags: list[str] | None = None,
) -> dict[str, str]:
    src = tmp_path / filename
    src.write_text(source, encoding="utf-8")
    _check_gfortran_syntax(tmp_path, src, extra_flags=gfortran_flags)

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

    parsed_out: dict[str, str] = {}
    for line in run.stdout.splitlines():
        if "=" in line:
            key, val = line.split("=", 1)
            parsed_out[key] = val
    return parsed_out


def test_unguarded_call_to_else_only_module_subroutine(tmp_path: Path) -> None:
    """Lowercase .f90 with cpp=True mirrors ModMesh_Mapping.f90:516,832-1218."""
    out = _transpile_compile_and_run(
        tmp_path,
        "else_only_sub.f90",
        _ELSE_ONLY_SUB_SRC,
        flags={"compiler": "gfortran", "cpp": True},
        gfortran_flags=["-cpp"],
    )
    assert out["OUT"] == "23"


def test_unguarded_call_to_else_only_subroutine_multiple_sites_and_derived_args(
    tmp_path: Path,
) -> None:
    """Multiple unguarded CALL sites with derived-type arguments to an #else-only callee."""
    out = _transpile_compile_and_run(
        tmp_path,
        "else_only_mesh.F90",
        _ELSE_ONLY_MULTI_CALL_DERIVED_SRC,
    )
    assert out["VAL"] == "26"
    assert out["ST"] == "0"
