"""Regression: an INTRINSIC-only declared name used in an array bound keeps its result type."""

from __future__ import annotations

from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


def test_intrinsic_max_in_automatic_array_bound_is_integer(tmp_path: Path) -> None:
    src = tmp_path / "intrinsic_bound.f"
    src.write_text(
        "      SUBROUTINE SUB( M, N, X )\n"
        "      IMPLICIT NONE\n"
        "      INTEGER            M, N\n"
        "      DOUBLE PRECISION   X\n"
        "      DOUBLE PRECISION   WNRM( MAX( M, N ) )\n"
        "      INTRINSIC          MAX\n"
        "      WNRM( 1 ) = X\n"
        "      X = WNRM( 1 )\n"
        "      RETURN\n"
        "      END\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    assert ctx.bound_program is not None
