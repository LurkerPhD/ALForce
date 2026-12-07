"""Regression tests for codegen performance optimizations (Batch 1)."""

from __future__ import annotations

from pathlib import Path

from alforce.cpp_ir.emitter import CppEmitter
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


def _cpp_text(ctx: object) -> str:
    emitter = CppEmitter()
    return "\n".join(str(emitter.emit_translation_unit(tu)) for tu in getattr(ctx, "cpp_program"))


def test_single_char_substring_comparison_uses_char_access(tmp_path: Path) -> None:
    src = tmp_path / "char_cmp.f90"
    src.write_text(
        "SUBROUTINE SCAN(ANAME, NAMES, N, J, FOUND)\n"
        "  CHARACTER*8 ANAME, NAMES(10)\n"
        "  INTEGER N, J, I, FOUND\n"
        "  DO I = 1, N\n"
        "    IF (ANAME(J:J) .NE. NAMES(I)(J:J)) CYCLE\n"
        "    IF (ANAME(J:J) .EQ. 'A') FOUND = I\n"
        "  END DO\n"
        "END SUBROUTINE\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "aname(j) != names(i)(j)" in text
    assert "aname(j) == 'A'" in text


def test_explicit_shape_dummy_with_whole_array_assign_uses_static_view(tmp_path: Path) -> None:
    src = tmp_path / "dummy_view.f90"
    src.write_text(
        "SUBROUTINE FOO(G)\n"
        "  REAL*8 G(3, 3)\n"
        "  CALL BAR(G)\n"
        "  G = 0.0D0\n"
        "END SUBROUTINE\n"
        "SUBROUTINE BAR(X)\n"
        "  REAL*8 X(3, 3)\n"
        "  X(1, 1) = 1.0D0\n"
        "END SUBROUTINE\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "f2c::array<f2c_r8, 2, f2c::ext<3, 3, 1, 1>> g" in text


def test_intent_in_char_variable_actual_avoids_fstring_dyn(tmp_path: Path) -> None:
    src = tmp_path / "char_arg.f90"
    src.write_text(
        "SUBROUTINE CALLER(JOBR, RES)\n"
        "  CHARACTER*1, INTENT(IN) :: JOBR\n"
        "  LOGICAL RES\n"
        "  LOGICAL, EXTERNAL :: LSAME\n"
        "  RES = LSAME(JOBR, 'R')\n"
        "END SUBROUTINE\n"
        "LOGICAL FUNCTION LSAME(CA, CB)\n"
        "  CHARACTER*1 CA, CB\n"
        "  LSAME = (CA .EQ. CB)\n"
        "END FUNCTION\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "fstring_dyn" not in text
