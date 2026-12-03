"""Regression tests for element-wise array and array-section assignment scalarization."""

from __future__ import annotations

from pathlib import Path

from src.cpp_ir.emitter import CppEmitter
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


def _cpp_text(ctx: object) -> str:
    emitter = CppEmitter()
    return "\n".join(str(emitter.emit_translation_unit(tu)) for tu in getattr(ctx, "cpp_program"))


def test_section_zero_fill_scalarizes_column_major(tmp_path: Path) -> None:
    src = tmp_path / "sec_zero.f90"
    src.write_text(
        "SUBROUTINE ZFILL(N, B, B1, PT)\n"
        "  INTEGER N, PT\n"
        "  REAL*8 B(6, N), B1(6, N, 4)\n"
        "  B(:,:) = 0.0D0\n"
        "  B1(:,:,PT) = 0.0D0\n"
        "END SUBROUTINE\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "f2c::sec::all" not in text
    assert "<f2c_i4><f2c_i4>" not in text
    assert "b.data()" in text
    assert "b1.data()" in text
    assert "_lv1" in text
    assert "_lv0" in text
    assert "= 0.0E0;" in text


def test_mitc_covariant_basis_shape_hoists_invariants_and_scalarizes(tmp_path: Path) -> None:
    src = tmp_path / "mitc_cov.f90"
    src.write_text(
        "SUBROUTINE COV(GP, ELGP, T, XEL, DPSHG, DIRECTOR, DIRT, G)\n"
        "  INTEGER GP, ELGP\n"
        "  REAL*8 T, XEL(ELGP, 3), DPSHG(2, ELGP), DIRECTOR(3, ELGP), DIRT(ELGP), G(3, 3)\n"
        "  G(:, 1) = G(:, 1) + XEL(GP, :) * DPSHG(1, GP) + DIRECTOR(:, GP) * T / 2.0D0 * DPSHG(1, GP) * DIRT(GP)\n"
        "END SUBROUTINE\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "f2c::sec::all" not in text
    assert "__inv0" in text
    assert "g.data()" in text
    assert "_lv0" in text


def test_whole_array_with_section_rhs_scalarizes_without_temp(tmp_path: Path) -> None:
    src = tmp_path / "sec_to_arr.f90"
    src.write_text(
        "SUBROUTINE ACCUM(N, PT, B1, H, B)\n"
        "  INTEGER N, PT\n"
        "  REAL*8 B1(6, N, 4), H(4), B(6, N)\n"
        "  B = B + B1(:, :, PT) * H(PT)\n"
        "END SUBROUTINE\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "f2c::sec::all" not in text
    assert "__inv0" in text
    assert "b.data()" in text
    assert "b1.data()" in text
    assert "_lv1" in text
    assert "_lv0" in text


def test_mitc_transform_b_hoists_product_invariants_and_data_pointers(tmp_path: Path) -> None:
    src = tmp_path / "mitc_tr.f90"
    src.write_text(
        "SUBROUTINE TR(ELGP, K, L, I, J, ROW, IJ_ROW, TRANSFORM, B, B_TR)\n"
        "  INTEGER ELGP, K, L, I, J, ROW, IJ_ROW\n"
        "  REAL*8 TRANSFORM(3, 3), B(6, 6 * ELGP), B_TR(6, 6 * ELGP)\n"
        "  B_TR(ROW, :) = B_TR(ROW, :) + TRANSFORM(K, I) * TRANSFORM(L, J) * B(IJ_ROW, :)\n"
        "END SUBROUTINE\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "<f2c_i4><f2c_i4>" not in text
    assert "__inv0" in text
    assert "__inv1" in text
    assert "b_tr.data()" in text
    assert "b.data()" in text
    assert "_lv0" in text


def test_overlapping_self_slice_and_allocatable_whole_lhs_do_not_scalarize(tmp_path: Path) -> None:
    src = tmp_path / "safety.f90"
    src.write_text(
        "SUBROUTINE SAFE(N, A, B, C)\n"
        "  INTEGER N\n"
        "  REAL*8 A(10), B(5), C(5)\n"
        "  REAL*8, ALLOCATABLE :: ALLOC_A(:)\n"
        "  A(2:N) = A(1:N-1)\n"
        "  ALLOC_A = B + C\n"
        "END SUBROUTINE\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "_lv0" not in text
    assert "alloc_a = b + c;" in text


def test_self_read_inside_intrinsic_call_does_not_scalarize(tmp_path: Path) -> None:
    src = tmp_path / "norm3.f90"
    src.write_text(
        "SUBROUTINE NORM3(NORMAL)\n"
        "  REAL*8 NORMAL(3)\n"
        "  NORMAL = NORMAL / SQRT(DOT_PRODUCT(NORMAL, NORMAL))\n"
        "END SUBROUTINE\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "_lv0" not in text


def test_offset_subexpression_parenthesizes_lhs_lower_bound(tmp_path: Path) -> None:
    src = tmp_path / "ppe_parens.f90"
    src.write_text(
        "SUBROUTINE PPE(K, GP, UNIT_PPE, NORMAL, PSH)\n"
        "  INTEGER K, GP\n"
        "  REAL*8 UNIT_PPE(24), NORMAL(3), PSH(4)\n"
        "  UNIT_PPE(K+1:K+3) = UNIT_PPE(K+1:K+3) + NORMAL * PSH(GP)\n"
        "END SUBROUTINE\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "1 - k + 1" not in text
    assert "(k + 1)" in text
