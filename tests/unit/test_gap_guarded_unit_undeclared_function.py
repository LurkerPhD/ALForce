"""Guarded program units calling undeclared functions must isolate as SOURCE_INVALID.

Provenance:
  - ``build_openfast`` (``benchmark/032-openfast/openfast``, stem ``WaveTank``):
    ``modules/aerodyn/src/BEMT.f90:2427-2528`` (in ``WaveTank.f90``'s transitive
    ``USE`` closure via ``AeroDyn_Inflow_C_Binding`` -> ``AeroDyn_Inflow`` ->
    ``AeroDyn`` -> ``BEMT``) wraps debug subroutine ``WriteDEBUGValuesToFile``
    in ``#ifdef DEBUG_BEMT_RESIDUAL ... #endif``. Line 2509 calls
    ``smoothStep(...)``, which is ``PRIVATE`` in ``BEMTUncoupled.f90`` and
    therefore undeclared in ``BEMT`` (under ``IMPLICIT NONE``).

  - Root cause:
    ``src/alforce/passes/_solve_call.py:657-674`` checks
    ``has_valid_sibling = arena.satisfiable(arena.and_(unit_g, arena.not_(guard))) is Proof.YES``
    before isolating an undeclared function call under ``IMPLICIT NONE`` into an
    ``InvalidSubdomainRecord(status=ConfigDomainStatus.SOURCE_INVALID)``.
    When an entire subroutine is wrapped in ``#ifdef DEBUG_BEMT_RESIDUAL``,
    ``unit_g`` equals ``guard`` (both are ``DEBUG_BEMT_RESIDUAL``), so
    ``and_(unit_g, not_(guard))`` is unsatisfiable even though ``not_(guard)``
    (the active build domain where the guarded subroutine does not exist) is
    satisfiable. As a result, ``_solve_call`` emits fatal ``E_UNBOUND`` /
    ``E_CONFLICT`` diagnostics ("function 'smoothStep' has no known result type"),
    refusing ``BEMT.f90`` and cascading through ``SemanticSealPass``'s cross-file
    closure to drop ``AeroDyn``, ``AeroDyn_Inflow``, ``AeroDyn_Inflow_C_Binding``,
    and ``WaveTank``.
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

_GUARDED_SUB_UNDECLARED_FN_SRC = """\
module m_guarded_sub_undef_fn
  implicit none
  private
  public :: compute_ok
contains
  subroutine compute_ok(x, res)
    real, intent(in) :: x
    real, intent(out) :: res
    res = x * 2.0 + 1.0
  end subroutine compute_ok

#ifdef DEBUG_BEMT_RESIDUAL
  subroutine write_debug_values(x)
    real, intent(in) :: x
    real :: phi
    phi = smooth_step(x)
    print *, phi
  end subroutine write_debug_values
#endif
end module m_guarded_sub_undef_fn

program p_guarded_sub_undef_fn
  use m_guarded_sub_undef_fn
  implicit none
  real :: ans
  call compute_ok(3.0, ans)
  print '(a,i0)', 'ANS=', nint(ans)
end program p_guarded_sub_undef_fn
"""

_HELPER_PRIVATE_FN_SRC = """\
module m_helper_priv
  implicit none
  private
  public :: public_scale
contains
  real function public_scale(val) result(out_val)
    real, intent(in) :: val
    out_val = val * 3.0
  end function public_scale

  real function smooth_step(val) result(out_val)
    real, intent(in) :: val
    out_val = val + 0.5
  end function smooth_step
end module m_helper_priv
"""

_BEMT_LIKE_USER_SRC = """\
module m_bemt_like
  use m_helper_priv
  implicit none
  private
  public :: run_bemt_step
contains
  subroutine run_bemt_step(val, out_val)
    real, intent(in) :: val
    real, intent(out) :: out_val
    out_val = public_scale(val)
  end subroutine run_bemt_step

#ifdef DEBUG_BEMT_RESIDUAL
  subroutine write_debug_residual(val)
    real, intent(in) :: val
    real :: phi
    phi = smooth_step(val) + smooth_step(val * 2.0)
    print *, phi
  end subroutine write_debug_residual
#endif
end module m_bemt_like
"""

_DOWNSTREAM_CALLER_SRC = """\
program p_downstream_caller
  use m_bemt_like
  implicit none
  real :: res
  call run_bemt_step(4.0, res)
  print '(a,i0)', 'RES=', nint(res)
end program p_downstream_caller
"""

_UNGUARDED_UNDECLARED_FN_SRC = """\
module m_unguarded_undef_fn
  implicit none
contains
  subroutine bad_sub(x)
    real, intent(inout) :: x
    x = smooth_step(x)
  end subroutine bad_sub
end module m_unguarded_undef_fn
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
    tmp_path: Path, sources: list[Path], extra_flags: list[str] | None = None,
) -> None:
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required for syntax validation")
    mod_dir = tmp_path / "mods"
    mod_dir.mkdir(parents=True, exist_ok=True)
    for src in sources:
        cmd = [gfortran, "-fsyntax-only", f"-I{mod_dir}", f"-J{mod_dir}"]
        if extra_flags:
            cmd.extend(extra_flags)
        cmd.append(str(src))
        subprocess.run(cmd, check=True)


def _transpile_compile_and_run(
    tmp_path: Path,
    file_specs: list[tuple[str, str]],
    *,
    flags: dict[str, object] | None = None,
    gfortran_flags: list[str] | None = None,
) -> dict[str, str]:
    src_paths: list[Path] = []
    for filename, source in file_specs:
        src = tmp_path / filename
        src.write_text(source, encoding="utf-8")
        src_paths.append(src)

    _check_gfortran_syntax(tmp_path, src_paths, extra_flags=gfortran_flags)

    parsed_files = [
        parse_source_file(src, include_dirs=[str(tmp_path)], flags=flags)
        for src in src_paths
    ]
    for parsed in parsed_files:
        assert parsed["status"] == "ok", parsed.get("errors")

    ctx = _make_ctx()
    if flags is not None:
        ctx.file_flags = {
            str(parsed["id"]): FileCompileFlags.from_dict(flags)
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

    exe_path = out_dir / "test_bin"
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


def test_guarded_subroutine_undeclared_function_isolated(tmp_path: Path) -> None:
    """Whole subroutine under #ifdef calling an undeclared function isolates as SOURCE_INVALID."""
    out = _transpile_compile_and_run(
        tmp_path,
        [("guarded_sub_undef_fn.f90", _GUARDED_SUB_UNDECLARED_FN_SRC)],
        flags={"compiler": "gfortran", "cpp": True},
        gfortran_flags=["-cpp"],
    )
    assert out["ANS"] == "7"


def test_guarded_subroutine_private_module_function_isolated(tmp_path: Path) -> None:
    """Cross-module private function in #ifdef-wrapped subroutine must not poison dependents."""
    out = _transpile_compile_and_run(
        tmp_path,
        [
            ("helper_priv.f90", _HELPER_PRIVATE_FN_SRC),
            ("bemt_like.f90", _BEMT_LIKE_USER_SRC),
            ("downstream_caller.f90", _DOWNSTREAM_CALLER_SRC),
        ],
        flags={"compiler": "gfortran", "cpp": True},
        gfortran_flags=["-cpp"],
    )
    assert out["RES"] == "12"


def test_unguarded_undeclared_function_still_fails(tmp_path: Path) -> None:
    """An unguarded undeclared function call under IMPLICIT NONE must still fail."""
    src = tmp_path / "unguarded_undef_fn.f90"
    src.write_text(_UNGUARDED_UNDECLARED_FN_SRC, encoding="utf-8")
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
    assert any("function 'smooth_step' has no known result type" in m for m in msgs), msgs
