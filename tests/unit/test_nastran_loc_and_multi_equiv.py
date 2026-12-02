"""Regression: EQUIVALENCE StorageID disambiguates declarator slots and LOC lowercases param names."""

from __future__ import annotations

from pathlib import Path

from src.cpp_ir.emitter import CppEmitter
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


def _cpp_text(ctx: object) -> str:
    emitter = CppEmitter()
    return "\n".join(str(emitter.emit_translation_unit(tu)) for tu in getattr(ctx, "cpp_program"))


def test_multiple_equiv_groups_from_single_declaration_get_distinct_buffers(tmp_path: Path) -> None:
    src = tmp_path / "multi_equiv.f"
    src.write_text(
        "      SUBROUTINE SUB(X)\n"
        "      INTEGER I1, J1\n"
        "      REAL ZI1, ZJ1\n"
        "      SAVE I1, J1, ZI1, ZJ1\n"
        "      EQUIVALENCE (I1, ZI1), (J1, ZJ1)\n"
        "      I1 = 1\n"
        "      J1 = 2\n"
        "      RETURN\n"
        "      ENTRY ENT(X)\n"
        "      X = ZI1 + ZJ1\n"
        "      RETURN\n"
        "      END\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "_f2c_save_equiv_sub__0" in text
    assert "_f2c_save_equiv_sub__1" in text
    assert text.count("_f2c_save_equiv_sub__0 = {}") == 1
    assert text.count("_f2c_save_equiv_sub__1 = {}") == 1


def test_loc_on_uppercase_dummy_uses_lowercase_void_ptr_param(tmp_path: Path) -> None:
    src = tmp_path / "loc_case.f"
    src.write_text(
        "      INTEGER FUNCTION FN(I)\n"
        "      INTEGER I\n"
        "      FN = LOC(I)\n"
        "      RETURN\n"
        "      END\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "f2c::loc(_p_i)" in text
    assert "_p_I" not in text
