"""Regression: parenthesized multiplication actual args in CALL are not alternate returns."""

from __future__ import annotations

from pathlib import Path

from alforce.cpp_ir.emitter import CppEmitter
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


def _cpp_text(ctx: object) -> str:
    emitter = CppEmitter()
    return "\n".join(str(emitter.emit_translation_unit(tu)) for tu in getattr(ctx, "cpp_program"))


def test_call_with_paren_mul_arg_preserves_trailing_args(tmp_path: Path) -> None:
    src = tmp_path / "call_mul.f"
    src.write_text(
        "      SUBROUTINE CALLER(N, INCX, THRESH)\n"
        "      INTEGER N, INCX\n"
        "      REAL THRESH\n"
        "      CALL SB1NRM2(N, (INCX-2)*2, THRESH)\n"
        "      RETURN\n"
        "      END\n"
        "      SUBROUTINE SB1NRM2(N, INCX, THRESH)\n"
        "      INTEGER N, INCX\n"
        "      REAL THRESH\n"
        "      RETURN\n"
        "      END\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "(incx - 2) * 2" in text
    assert "f2c_arg(thresh)" in text or "&thresh" in text
    assert "nullptr" not in text


def test_call_with_nested_paren_mul_arg_preserves_all_four_args(tmp_path: Path) -> None:
    src = tmp_path / "call_mul4.f"
    src.write_text(
        "      SUBROUTINE CALLER(A, NB, N, B, C)\n"
        "      INTEGER A, NB, N, B, C\n"
        "      CALL CALLEE(A, (3*NB+1)*N, B, C)\n"
        "      RETURN\n"
        "      END\n"
        "      SUBROUTINE CALLEE(A, L, B, C)\n"
        "      INTEGER A, L, B, C\n"
        "      RETURN\n"
        "      END\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "(3 * nb + 1) * n" in text
    assert "&b" in text
    assert "&c" in text
    assert "nullptr" not in text


def test_call_with_paren_mul_arg_and_real_alt_return(tmp_path: Path) -> None:
    src = tmp_path / "call_mul_alt.f"
    src.write_text(
        "      SUBROUTINE CALLER(N, INCX)\n"
        "      INTEGER N, INCX\n"
        "      CALL WITH_ALT(N, (INCX-2)*2, *10)\n"
        "      RETURN\n"
        "   10 CONTINUE\n"
        "      RETURN\n"
        "      END\n"
        "      SUBROUTINE WITH_ALT(N, INCX, *)\n"
        "      INTEGER N, INCX\n"
        "      RETURN 1\n"
        "      END\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "(incx - 2) * 2" in text
    assert "label_10" in text
