"""Unit tests for PARAMETER folding and string-literal preservation in Path A.

PARAMETER constants used in bounds, ``DATA``, and ``COMMON`` must fold cleanly
via Path A without ever rewriting string literals (such as ``'TYPE BUSH'`` or
``'B U S H'`` when ``S`` is also a PARAMETER).  Also pins constant-value
folding rules (kind suffixes stripped from values, invalid ``.NOT.`` on
integers rejected, negative integer power handled as integer arithmetic).
"""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.passes.solve_const import apply_unary_const
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker
from src.type_mapping import fold_const_extent, nonneg_extent


def _run_fortran(tmp_path: Path, code: str) -> tuple[PassContext, object, Path]:
    src = tmp_path / "pfold.f90"
    src.write_text(code, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": "pfold", "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    return ctx, res, src


def _param_values(ctx: PassContext) -> dict[str, object]:
    bp = ctx.bound_program
    assert bp is not None
    out: dict[str, object] = {}
    for ent in bp.entities:
        cv = bp.constant_value(ent.entity_id)
        if cv and cv.cases:
            for np in bp.names_for(ent.entity_id):
                out[np.emitted_name] = cv.cases[0].value
    return out


class TestFoldParamRefsAndStrings:
    def test_folds_bounds_data_and_common_without_corrupting_string_literals(self, tmp_path: Path) -> None:
        code = (
            "program p\n"
            "  implicit none\n"
            "  real, parameter :: s = 0.0\n"
            "  integer, parameter :: n = 6, k = -1\n"
            "  real :: a(n), b(n - 1), r\n"
            "  common /c/ a\n"
            "  data r /s/\n"
            "  a(1) = 1.0\n"
            "  b(1) = r\n"
            "  write(*, *) 'TYPE BUSH'\n"
            "  write(*, *) 'B U S H'\n"
            "  write(*, *) 'say \"n\" now'\n"
            "  write(*, *) k + 4\n"
            "end program p\n"
        )
        ctx, res, src = _run_fortran(tmp_path, code)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        cpp = ctx._emitted[str(src)]["cpp"]
        assert '"TYPE BUSH"' in cpp
        assert '"B U S H"' in cpp
        assert '"say \\"n\\" now"' in cpp
        assert "f2c::array<f2c_r4, 1, f2c::ext<5, 1>, f2c::own> b;" in cpp
        assert "char c_[24];" in cpp
        assert "r = 0.0f;" in cpp

    def test_fold_const_extent_and_nonneg_extent(self) -> None:
        assert fold_const_extent("6") == "6"
        assert fold_const_extent("6 - 1") == "5"
        assert nonneg_extent("-3") == "0"
        assert fold_const_extent("ncols") == "ncols"


class TestConstantValueChannel:
    def test_an_integer_kind_suffix_is_not_part_of_the_value(self, tmp_path: Path) -> None:
        ctx, res, _ = _run_fortran(
            tmp_path,
            "program p\n"
            "  implicit none\n"
            "  integer(8), parameter :: val = 2_8 + 1\n"
            "  print *, val\n"
            "end program p\n",
        )
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        assert _param_values(ctx)["val"] == 3

    def test_a_real_kind_suffix_is_not_part_of_the_value(self, tmp_path: Path) -> None:
        ctx, res, _ = _run_fortran(
            tmp_path,
            "program p\n"
            "  implicit none\n"
            "  real(8), parameter :: val = 0.5_8 * 1\n"
            "  print *, val\n"
            "end program p\n",
        )
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        assert _param_values(ctx)["val"] == 0.5

    def test_a_not_operator_on_integer_does_not_fold_to_its_operand(self, tmp_path: Path) -> None:
        assert apply_unary_const(".NOT.", 1) is None
        _ctx, res, _ = _run_fortran(
            tmp_path,
            "program p\n"
            "  implicit none\n"
            "  logical, parameter :: bad = .not. 1\n"
            "end program p\n",
        )
        assert not res.ok

    def test_an_integer_negative_power_stays_integer_zero(self, tmp_path: Path) -> None:
        ctx, res, _ = _run_fortran(
            tmp_path,
            "program p\n"
            "  implicit none\n"
            "  integer, parameter :: pval = 2 ** (-1)\n"
            "  print *, pval\n"
            "end program p\n",
        )
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        assert _param_values(ctx)["pval"] == 0
        assert isinstance(_param_values(ctx)["pval"], int)
