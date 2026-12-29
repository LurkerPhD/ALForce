"""Guarded dead-branch undeclared variable references must isolate as SOURCE_INVALID.

Provenance:
  - ``build_openfast`` (``benchmark/032-openfast/openfast``, stem ``FAST_Prog``):
    1. ``modules/soildyn/src/REDWINinterface.f90:103-116`` (in ``FAST_Prog.f90``'s
       transitive ``USE`` closure via ``FAST_Subs`` -> ``SoilDyn`` ->
       ``REDWINinterface``) has a dead ``#ifdef STATIC_DLL_LOAD ... #else ... #endif``
       branch inside ``CallREDWINdll`` (under ``IMPLICIT NONE``) that passes
       undeclared identifiers ``PROPSFILE`` and ``LDISPFILE`` to
       ``CALL INTERFACEFOUNDATION(...)``. In the active build configuration
       (``~STATIC_DLL_LOAD``), the ``#else`` branch executes valid code using
       ``dll_data%PROPSfile`` and ``dll_data%LDISPfile``.
    2. ``modules/turbsim/src/TS_FileIO.f90:5408-5414`` (blocking ``TS_FileIO``
       and ``TurbSim``) has a single-arm ``#ifdef MVK ... #endif`` block inside
       ``CalcIECScalingParams`` (under ``IMPLICIT NONE``) referencing undeclared
       derived-type variable ``p`` (``p%met%z0``, ``p%met%fc``), while the rest
       of the subroutine is valid under ``~MVK``.

  - Root cause:
    ``CollectionValidationPass`` (``src/alforce/passes/collection_validation.py:169-198``)
    only isolates an unresolved identifier under ``IMPLICIT NONE`` as
    ``InvalidSubdomainRecord(status=ConfigDomainStatus.SOURCE_INVALID)`` when
    ``arena.satisfiable(resolved_guard) is Proof.YES`` (i.e. when the same
    identifier is declared in some other configuration arm). When an identifier
    is never declared anywhere in scope, ``res.unresolved_guard == ref.guard``,
    so ``resolved_guard = ref.guard & ~res.unresolved_guard`` is unsatisfiable
    even though the complementary configuration domain ``~res.unresolved_guard``
    is satisfiable and valid (unlike ``_solve_state.accept_invalid_guard`` and
    ``operation_plan._try_isolate_source_invalid``, which check
    ``arena.satisfiable(arena.not_(guard)) is not Proof.NO``). As a result,
    ``CollectionValidationPass`` emits fatal ``E_UNBOUND: [source_invalid]``
    and ``SemanticSealPass``'s cross-file closure drops all 10 dependents of
    ``REDWINinterface`` (including ``SoilDyn``, ``FAST_Subs``, and ``FAST_Prog``)
    and both ``TS_FileIO`` / ``TurbSim``.

  - Note for TDD:
    Existing unit tests ``test_m10_sparse_domain.py::test_whole_domain_invalid_under_implicit_none_rejected``
    and ``test_gap_guarded_missing_use_collection_validation.py::test_guarded_macro_input_missing_with_resolved_use_still_rejects_unrelated_undeclared``
    currently assert ``not res.ok`` on single-arm ``#ifdef`` undeclared variables;
    reconcile that contract carefully when fixing ``CollectionValidationPass``.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from alforce.compile_commands import FileCompileFlags
from alforce.hir.semantic_values import ConfigDomainStatus
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INCLUDE = REPO_ROOT / "src" / "alforce"

_REDWIN_LIKE_SRC = """\
module m_redwin_like
  implicit none
  private
  public :: dll_data_t, call_redwin

  type :: dll_data_t
    integer :: id_task = 0
    character(len=45) :: props_file = ''
    character(len=45) :: ldisp_file = ''
  end type dll_data_t

#ifdef STATIC_DLL_LOAD
  interface
    subroutine interface_foundation(propsfile, ldispfile, id_task)
      character(len=1), intent(inout) :: propsfile(45)
      character(len=1), intent(inout) :: ldispfile(45)
      integer, intent(inout) :: id_task
    end subroutine interface_foundation
  end interface
#endif

contains
  subroutine call_redwin(dll_data, out_val)
    type(dll_data_t), intent(inout) :: dll_data
    integer, intent(out) :: out_val
#ifdef STATIC_DLL_LOAD
    call interface_foundation(PROPSFILE, LDISPFILE, dll_data%id_task)
#else
    dll_data%id_task = dll_data%id_task + 1
#endif
    out_val = dll_data%id_task
  end subroutine call_redwin
end module m_redwin_like
"""

_SOILDYN_LIKE_SRC = """\
module m_soildyn_like
  use m_redwin_like, only: dll_data_t, call_redwin
  implicit none
  private
  public :: run_soildyn
contains
  subroutine run_soildyn(seed, ans)
    integer, intent(in) :: seed
    integer, intent(out) :: ans
    type(dll_data_t) :: d
    d%id_task = seed
    call call_redwin(d, ans)
  end subroutine run_soildyn
end module m_soildyn_like
"""

_FAST_PROG_LIKE_SRC = """\
program p_fast_like
  use m_soildyn_like, only: run_soildyn
  implicit none
  integer :: ans
  call run_soildyn(41, ans)
  print '(a,i0)', 'ANS=', ans
end program p_fast_like
"""

_MVK_LIKE_SRC = """\
module m_mvk_like
  implicit none
  private
  public :: calc_scaling
  logical, parameter :: mvk = .false.
contains
  subroutine calc_scaling(u_hub, out_val)
    real, intent(in) :: u_hub
    real, intent(out) :: out_val
    out_val = u_hub * 2.0
#ifdef MVK
    if (mvk) then
      p%met%z0 = u_hub + p%met%fc
    end if
#endif
  end subroutine calc_scaling
end module m_mvk_like

program p_mvk_driver
  use m_mvk_like, only: calc_scaling
  implicit none
  real :: ans
  call calc_scaling(6.0, ans)
  print '(a,i0)', 'ANS=', nint(ans)
end program p_mvk_driver
"""

_UNGUARDED_UNDECLARED_VAR_SRC = """\
module m_unguarded_undeclared_var
  implicit none
contains
  subroutine bad_sub(x)
    integer, intent(out) :: x
    x = undeclared_var + 1
  end subroutine bad_sub
end module m_unguarded_undeclared_var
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
    invalid_macro: str | None = None,
) -> tuple[PassContext, dict[str, str]]:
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
    assert ctx.bound_program is not None
    assert any(
        rec.status is ConfigDomainStatus.SOURCE_INVALID
        for rec in ctx.bound_program.invalid_subdomains
    ), "expected SOURCE_INVALID subdomain record for guarded dead branch"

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

    base_cmd = [
        gxx,
        "-std=c++17",
        "-fno-strict-aliasing",
        "-DF2C_ABI_GFORTRAN",
        "-DF2C_COMPILER_GFORTRAN",
        "-DF2C_FC_GFORTRAN",
        "-DF2C_NO_BLAS",
        f"-I{RUNTIME_INCLUDE}",
        f"-I{out_dir}",
    ]

    exe_path = out_dir / "test_bin"
    comp = subprocess.run(
        [*base_cmd, *[str(p) for p in cpp_paths], "-lm", "-o", str(exe_path)],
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

    if invalid_macro is not None:
        bad_comp = subprocess.run(
            [
                *base_cmd,
                f"-D{invalid_macro}",
                *[str(p) for p in cpp_paths],
                "-lm",
                "-o",
                str(out_dir / "bad_bin"),
            ],
            cwd=out_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        assert bad_comp.returncode != 0, (
            f"expected compile failure under -D{invalid_macro}"
        )

    parsed_out: dict[str, str] = {}
    for line in run.stdout.splitlines():
        if "=" in line:
            key, val = line.split("=", 1)
            parsed_out[key] = val
    return ctx, parsed_out


def test_guarded_ifdef_else_undeclared_call_args_isolated(tmp_path: Path) -> None:
    """Dead #ifdef branch with undeclared CALL args must not poison dependents."""
    _ctx, out = _transpile_compile_and_run(
        tmp_path,
        [
            ("redwin_like.f90", _REDWIN_LIKE_SRC),
            ("soildyn_like.f90", _SOILDYN_LIKE_SRC),
            ("fast_prog_like.f90", _FAST_PROG_LIKE_SRC),
        ],
        flags={"compiler": "gfortran", "cpp": True},
        gfortran_flags=["-cpp"],
        invalid_macro="STATIC_DLL_LOAD",
    )
    assert out["ANS"] == "42"


def test_guarded_single_arm_undeclared_member_base_isolated(tmp_path: Path) -> None:
    """Single-arm #ifdef referencing an undeclared derived-type variable isolates cleanly."""
    _ctx, out = _transpile_compile_and_run(
        tmp_path,
        [("mvk_like.f90", _MVK_LIKE_SRC)],
        flags={"compiler": "gfortran", "cpp": True},
        gfortran_flags=["-cpp"],
        invalid_macro="MVK",
    )
    assert out["ANS"] == "12"


def test_unguarded_undeclared_var_still_rejected(tmp_path: Path) -> None:
    """Unconditionally undeclared variable under IMPLICIT NONE must still fail."""
    src = tmp_path / "unguarded_undeclared_var.f90"
    src.write_text(_UNGUARDED_UNDECLARED_VAR_SRC, encoding="utf-8")
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = _make_ctx()
    res = create_full_pipeline().run(
        ctx,
        {"step": "parse", "files": [parsed]},
        fail_fast=False,
    )
    assert not res.ok
    errors = list(res.diagnostics.errors())
    assert any(
        d.code == "E_UNBOUND" and "'undeclared_var'" in d.message
        for d in errors
    ), errors
