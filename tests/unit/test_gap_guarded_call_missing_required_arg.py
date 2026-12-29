"""Guarded calls omitting required arguments must isolate as SOURCE_INVALID, not abort valid builds.

Provenance:
  - ``build_openfast`` (``benchmark/032-openfast/openfast``, stem ``WaveTank``):
    1. ``modules/aerodyn/src/BEMT.f90:2427-2475`` (in ``WaveTank.f90``'s
       transitive ``USE`` closure via ``AeroDyn_Inflow_C_Binding`` →
       ``AeroDyn_Inflow`` → ``AeroDyn`` → ``BEMT``) wraps debug subroutine
       ``WriteDEBUGValuesToFile`` in ``#ifdef DEBUG_BEMT_RESIDUAL`` and calls
       ``ComputePhiWithInduction`` with 4 arguments instead of its 6 required
       formal parameters (omitting ``cantAngle`` and ``xVelCorr``).
    2. ``modules/servodyn/src/BladedInterface.f90:390-399`` wraps
       ``CALL BladedInterface_End(u, p, m, ErrStat2, ErrMsg2)`` inside
       ``#ifdef LOAD_DLL_TWICE_FOR_LOGGING_CHANNELS``, omitting the 6th
       required parameter ``ErrMsg`` (the 6-parameter signature is
       ``(u, p, m, xd, ErrStat, ErrMsg)``).

  - Root cause:
    ``OperationPlanPass`` (``src/alforce/passes/operation_plan.py:960-962``)
    unconditionally emits ``dc.error("E_CONFLICT", "missing required argument ...")``
    and skips adding an ``ArgumentPlan`` case whenever ``actual_node is None``
    for a non-optional formal parameter, even when the call's ``active`` guard
    is a strict preprocessor-guarded subdomain (``!active`` is satisfiable).
    That leaves ``CallPlan.argument_slots[position].missing`` uncovered without
    an ``InvalidSubdomainRecord(status=ConfigDomainStatus.SOURCE_INVALID)``,
    causing ``BoundValidationPass`` (``src/alforce/passes/bound_validation.py:627``)
    to raise ``error[E_BOUND]: incomplete or conflicting plan`` and aborting
    the entire 292-file OpenFAST transpilation with 0 emitted files.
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

_GUARDED_SUB_MISSING_ARGS_SRC = """\
module m_guarded_sub_missing_args
  implicit none
contains
  integer function compute_val(a, b, c, d)
    integer, intent(in) :: a, b, c, d
    compute_val = a + 2 * b + 3 * c + 4 * d
  end function compute_val

  subroutine run_valid(x, out_val)
    integer, intent(in) :: x
    integer, intent(out) :: out_val
    out_val = compute_val(x, 2, 3, 4)
  end subroutine run_valid

#ifdef DEBUG_BEMT_RESIDUAL
  subroutine write_debug_values(x)
    integer, intent(in) :: x
    integer :: tmp
    tmp = compute_val(x, 2)
    print *, tmp
  end subroutine write_debug_values
#endif
end module m_guarded_sub_missing_args

program p_guarded_sub_missing_args
  use m_guarded_sub_missing_args
  implicit none
  integer :: ans
  call run_valid(5, ans)
  print '(a,i0)', 'ANS=', ans
end program p_guarded_sub_missing_args
"""

_GUARDED_STMT_MISSING_ARG_SRC = """\
module m_guarded_stmt_missing_arg
  implicit none
contains
  subroutine finish_op(a, b, c)
    integer, intent(in) :: a, b
    integer, intent(out) :: c
    c = a * 10 + b
  end subroutine finish_op

  subroutine run_init(x, res)
    integer, intent(in) :: x
    integer, intent(out) :: res
#ifdef LOAD_DLL_TWICE_FOR_LOGGING_CHANNELS
    call finish_op(x, 1)
#endif
    call finish_op(x, 7, res)
  end subroutine run_init
end module m_guarded_stmt_missing_arg

program p_guarded_stmt_missing_arg
  use m_guarded_stmt_missing_arg
  implicit none
  integer :: out_val
  call run_init(3, out_val)
  print '(a,i0)', 'RES=', out_val
end program p_guarded_stmt_missing_arg
"""

_UNGUARDED_MISSING_ARG_SRC = """\
module m_unguarded_missing_arg
  implicit none
contains
  subroutine finish_op(a, b, c)
    integer, intent(in) :: a, b
    integer, intent(out) :: c
    c = a + b
  end subroutine finish_op

  subroutine bad_caller(x)
    integer, intent(in) :: x
    call finish_op(x, 1)
  end subroutine bad_caller
end module m_unguarded_missing_arg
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


def test_guarded_subroutine_call_missing_required_args(tmp_path: Path) -> None:
    """Guarded debug subroutine omitting required args mirrors BEMT.f90:2427-2475."""
    out = _transpile_compile_and_run(
        tmp_path,
        "guarded_sub_missing_args.f90",
        _GUARDED_SUB_MISSING_ARGS_SRC,
        flags={"compiler": "gfortran", "cpp": True},
        gfortran_flags=["-cpp"],
    )
    assert out["ANS"] == "34"


def test_guarded_statement_call_missing_required_arg(tmp_path: Path) -> None:
    """Guarded statement CALL omitting a required arg mirrors BladedInterface.f90:390-399."""
    out = _transpile_compile_and_run(
        tmp_path,
        "guarded_stmt_missing_arg.f90",
        _GUARDED_STMT_MISSING_ARG_SRC,
        flags={"compiler": "gfortran", "cpp": True},
        gfortran_flags=["-cpp"],
    )
    assert out["RES"] == "37"


def test_unguarded_call_missing_required_arg_still_fails(tmp_path: Path) -> None:
    """An unguarded call omitting a required argument must still be rejected."""
    src = tmp_path / "unguarded_missing_arg.f90"
    src.write_text(_UNGUARDED_MISSING_ARG_SRC, encoding="utf-8")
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
    assert any("missing required argument 'c'" in m for m in msgs), msgs
