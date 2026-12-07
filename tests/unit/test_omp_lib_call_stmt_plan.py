"""Regression: CALL of an intrinsic-module subroutine (OMP_LIB) seals an intrinsic call plan."""

from __future__ import annotations

from pathlib import Path

from alforce.cpp_ir.emitter import CppEmitter
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


def _cpp_text(ctx: object) -> str:
    emitter = CppEmitter()
    return "\n".join(str(emitter.emit_translation_unit(tu)) for tu in getattr(ctx, "cpp_program"))

_OMP_SRC = (
    "      PROGRAM P\n"
    "#if defined(_OPENMP)\n"
    "      use omp_lib\n"
    "#endif\n"
    "      INTEGER N_THREADS, ONE_THREAD\n"
    "#if defined(_OPENMP)\n"
    "      N_THREADS = OMP_GET_MAX_THREADS()\n"
    "      ONE_THREAD = 1\n"
    "      CALL OMP_SET_NUM_THREADS(ONE_THREAD)\n"
    "#endif\n"
    "      END\n"
)


def test_call_omp_set_num_threads_lowers_to_runtime_call(tmp_path: Path) -> None:
    src = tmp_path / "omp_call.F"
    src.write_text(_OMP_SRC, encoding="utf-8")

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "#include <omp.h>" in text
    assert "omp_get_max_threads()" in text
    assert "omp_set_num_threads(one_thread)" in text


def test_call_omp_set_num_threads_without_use_stays_external(tmp_path: Path) -> None:
    src = tmp_path / "omp_ext.f"
    src.write_text(
        "      SUBROUTINE S( N )\n"
        "      INTEGER N\n"
        "      CALL OMP_SET_NUM_THREADS( N )\n"
        "      END\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    assert "omp_set_num_threads_" in _cpp_text(ctx)
