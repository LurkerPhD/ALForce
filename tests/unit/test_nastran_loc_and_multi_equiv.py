"""Regression: EQUIVALENCE StorageID disambiguates declarator slots and LOC lowercases param names."""

from __future__ import annotations

from pathlib import Path

from alforce.cpp_ir.emitter import CppEmitter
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


def test_cross_file_proc_actual_uses_header_without_local_void_decl(tmp_path: Path) -> None:
    def_src = tmp_path / "def_mod.f"
    def_src.write_text(
        "      INTEGER FUNCTION FOO(X)\n"
        "      INTEGER X, BAR\n"
        "      FOO = X + 1\n"
        "      RETURN\n"
        "      ENTRY BAR(X)\n"
        "      BAR = X + 2\n"
        "      RETURN\n"
        "      END\n",
        encoding="utf-8",
    )
    caller_src = tmp_path / "caller.f"
    caller_src.write_text(
        "      SUBROUTINE CALLER(N)\n"
        "      INTEGER N, BAR, Y\n"
        "      EXTERNAL BAR\n"
        "      Y = BAR(N)\n"
        "      CALL APPLY(BAR)\n"
        "      END\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(caller_src, extra_sources=[def_src])

    assert res.ok, res.diagnostics.errors()
    emitter = CppEmitter()
    caller_tu = next(tu for tu in ctx.cpp_program if Path(tu.source_path).name == "caller.f")
    caller_cpp = str(emitter.emit_translation_unit(caller_tu))
    assert '#include "def_mod.h"' in caller_cpp
    assert "void bar_();" not in caller_cpp


def test_common_char_array_elem_internal_write_has_no_ptr_deref(tmp_path: Path) -> None:
    src = tmp_path / "common_char_io.f"
    src.write_text(
        "      SUBROUTINE S()\n"
        "      CHARACTER*80 DSNAMES(21)\n"
        "      COMMON /BLK/ DSNAMES\n"
        "      WRITE(DSNAMES(13), '(I2)') 13\n"
        "      END\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "f2c::sprintf(dsnames(13)" in text
    assert "._ptr" not in text


def test_hoisted_save_explicit_shape_arrays_construct_with_bounds(tmp_path: Path) -> None:
    src = tmp_path / "hoist_arr.f"
    src.write_text(
        "      SUBROUTINE SUB(K)\n"
        "      INTEGER K, X, CARD1(80), B(0:5)\n"
        "      SAVE X, CARD1, B\n"
        "      CARD1(1) = K\n"
        "      B(0) = K\n"
        "      X = K\n"
        "      RETURN\n"
        "      ENTRY ENT(K)\n"
        "      K = CARD1(1) + B(0) + X\n"
        "      RETURN\n"
        "      END\n",
        encoding="utf-8",
    )

    ctx, res, _ = _run_bound_pipeline(src)

    assert res.ok, res.diagnostics.errors()
    text = _cpp_text(ctx)
    assert "static f2c::array<f2c_i4> _f2c_save_sub__card1(80);" in text
    assert (
        "static f2c::array<f2c_i4> _f2c_save_sub__b(std::array<int, 1>{6}, std::array<int, 1>{0});"
        in text
    )
    assert "static f2c_i4 _f2c_save_sub__x = {};" in text
