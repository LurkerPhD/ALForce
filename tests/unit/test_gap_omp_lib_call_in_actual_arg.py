"""OMP_LIB intrinsic-module calls inside call actuals/subscripts emit uppercase names.

Provenance:
  - ``build_openfast/f2c_log/baseline.log`` (BUILD_FAIL):
    ``modules/version/src/VersionInfo.cpp:118:231: error: 'OMP_GET_NUM_THREADS' was not declared in this scope``
    ``modules/version/src/VersionInfo.cpp:118:374: error: 'OMP_GET_MAX_THREADS' was not declared in this scope``
  - ``benchmark/032-openfast/openfast/modules/version/src/VersionInfo.f90:130``
    (subroutine ``DispCompileRuntimeInfo``):
    ``call WrScr(' - OpenMP: Yes, number of threads: '//trim(Num2LStr(omp_get_num_threads()))//'/'//trim(Num2LStr(omp_get_max_threads())))``

Root cause:
  In ``src/alforce/passes/_op_plan_overrides.py``, ``plan_intrinsic_calls()``
  resolves ``runtime_target`` for intrinsic-module procedures (such as
  ``OMP_LIB``'s ``omp_get_num_threads`` / ``omp_get_max_threads``) by looking up
  the call node's enclosing unit scope via ``_get_node_to_unit_scope()``.
  However, ``_get_node_to_unit_scope()`` only descends into ``SourceChild``,
  ``SourceSequenceValue``, ``SourceChoice``, ``SourceFieldValueChoice``, and
  objects exposing ``source_order`` / ``entries`` — it does not descend into
  wrapper containers such as ``SourceActual`` (call arguments) or array
  subscript wrappers.  As a result, nested ``OMP_LIB`` function calls inside
  function/subroutine actual arguments or array subscripts are missing from
  ``node_to_unit_scope``, receive ``runtime_target=""`` in
  ``IntrinsicCallVariant``, and fall through in ``_expr_call.py`` to the
  uppercased fallback ``OMP_GET_NUM_THREADS()`` / ``OMP_GET_MAX_THREADS()``,
  which ``g++ -fopenmp`` rejects as undeclared.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_ACTUAL_ARG_SOURCE = """\
module m_omp_actual_arg
  implicit none
  interface num2lstr
    module procedure int2lstr
  end interface
contains
  function int2lstr(n) result(s)
    integer, intent(in) :: n
    character(len=11) :: s
    write(s, '(i0)') n
  end function int2lstr

  subroutine record_threads(n)
    integer, intent(in) :: n
    if (n < 0) stop 1
  end subroutine record_threads

  subroutine disp_omp_info(msg)
#ifdef _OPENMP
    use omp_lib
#endif
    character(len=64), intent(out) :: msg
    msg = 'no'
#ifdef _OPENMP
    !$omp parallel default(shared)
    if (omp_get_thread_num() == 0) then
      msg = trim(num2lstr(omp_get_num_threads())) // '/' // trim(num2lstr(omp_get_max_threads()))
      call record_threads(omp_get_num_threads())
    end if
    !$omp end parallel
#endif
  end subroutine disp_omp_info
end module m_omp_actual_arg
"""

_SUBSCRIPT_SOURCE = """\
module m_omp_subscript
  implicit none
contains
  subroutine read_slot(arr, val)
#ifdef _OPENMP
    use omp_lib
#endif
    integer, intent(in) :: arr(64)
    integer, intent(out) :: val
    val = 0
#ifdef _OPENMP
    !$omp parallel default(shared)
    if (omp_get_thread_num() == 0) then
      val = arr(omp_get_num_threads())
    end if
    !$omp end parallel
#endif
  end subroutine read_slot
end module m_omp_subscript
"""


def _check_gfortran_openmp_compile(tmp_path: Path, source: Path) -> None:
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required for Fortran reference validation")
    res = subprocess.run(
        [
            gfortran,
            "-fopenmp",
            "-J",
            str(tmp_path),
            "-c",
            str(source),
            "-o",
            str(tmp_path / f"{source.stem}.f.o"),
        ],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr


def _compile_emitted_cpp_openmp(tmp_path: Path, source: Path, emitted: dict[str, str]) -> None:
    gxx = shutil.which("g++")
    if gxx is None:
        pytest.skip("g++ is required for C++ compile validation")
    (tmp_path / f"{source.stem}.h").write_text(emitted["h"], encoding="utf-8")
    cpp = tmp_path / f"{source.stem}.cpp"
    cpp.write_text(emitted["cpp"], encoding="utf-8")
    res = subprocess.run(
        [
            gxx,
            "-std=c++17",
            "-fopenmp",
            "-c",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp),
            "-o",
            str(tmp_path / f"{source.stem}.cpp.o"),
        ],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr


def test_omp_lib_function_call_as_actual_argument_emits_lowercase_and_compiles(
    tmp_path: Path,
) -> None:
    source = tmp_path / "m_omp_actual_arg.F90"
    source.write_text(_ACTUAL_ARG_SOURCE, encoding="utf-8")
    _check_gfortran_openmp_compile(tmp_path, source)

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]

    emitted = ctx._emitted[str(source)]
    cpp_text = emitted["cpp"]
    assert "OMP_GET_NUM_THREADS" not in cpp_text
    assert "OMP_GET_MAX_THREADS" not in cpp_text
    assert "omp_get_num_threads()" in cpp_text
    assert "omp_get_max_threads()" in cpp_text

    _compile_emitted_cpp_openmp(tmp_path, source, emitted)


def test_omp_lib_function_call_in_array_subscript_emits_lowercase_and_compiles(
    tmp_path: Path,
) -> None:
    source = tmp_path / "m_omp_subscript.F90"
    source.write_text(_SUBSCRIPT_SOURCE, encoding="utf-8")
    _check_gfortran_openmp_compile(tmp_path, source)

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]

    emitted = ctx._emitted[str(source)]
    cpp_text = emitted["cpp"]
    assert "OMP_GET_NUM_THREADS" not in cpp_text
    assert "omp_get_num_threads()" in cpp_text

    _compile_emitted_cpp_openmp(tmp_path, source, emitted)
