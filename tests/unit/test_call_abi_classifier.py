"""Path A tests for call argument classification and ABI lowering.

Pins the distinction between scalar CHARACTER actuals, CHARACTER literals,
CHARACTER array actuals (must pass ``f2c_arg`` + element length, never scalar
``.data()``), CHARACTER array elements (scalar CHARACTER), INTEGER variables,
and INTEGER literals through ``OperationPlanPass`` (``CallPlan``/``ArgumentPlan``)
and ``BoundLoweringPass``.
"""

from __future__ import annotations

from pathlib import Path

from src.hir.semantic_plans import ArgumentPlan, CallPlan, PassingKind
from src.hir.semantic_values import IntrinsicCategory, IntrinsicTypeExpr
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _compile_call_case(tmp_path: Path, actual_expr: str) -> tuple[ArgumentPlan, str]:
    src = tmp_path / "call_case.f90"
    src.write_text(
        "subroutine u(scalar_char, char_array, int_var)\n"
        "  character(len=1) :: scalar_char\n"
        "  character(len=1) :: char_array(4)\n"
        "  integer :: int_var\n"
        "  external ext_sub\n"
        f"  call ext_sub({actual_expr})\n"
        "end subroutine u\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": src.stem, "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(preproc)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    assert ctx.bound_program is not None
    call_plans = [p for _, p in ctx.bound_program.operations if isinstance(p, CallPlan)]
    assert len(call_plans) == 1
    arg_plan = call_plans[0].argument_slots[0].cases[0].value
    return arg_plan, ctx._emitted[str(src)]["cpp"]


class TestPathACallArgClassification:
    def test_scalar_char_var_is_scalar_char_with_hidden_len(self, tmp_path: Path):
        arg, cpp = _compile_call_case(tmp_path, "scalar_char")
        assert isinstance(arg.actual_type, IntrinsicTypeExpr)
        assert arg.actual_type.category is IntrinsicCategory.CHARACTER
        assert arg.actual_rank == 0
        assert arg.actual_is_char_array is False
        assert arg.hidden_char_len_needed is True
        assert "scalar_char.data()" in cpp
        assert "f2c::len<f2c_i4>(scalar_char)" in cpp

    def test_char_literal_is_scalar_char_with_hidden_len(self, tmp_path: Path):
        arg, cpp = _compile_call_case(tmp_path, "'U'")
        assert isinstance(arg.actual_type, IntrinsicTypeExpr)
        assert arg.actual_type.category is IntrinsicCategory.CHARACTER
        assert arg.actual_rank == 0
        assert arg.actual_is_char_array is False
        assert arg.hidden_char_len_needed is True
        assert "F2C_ABI_PROC(ext_sub)(" in cpp

    def test_char_array_var_is_char_array_and_passes_f2c_arg(self, tmp_path: Path):
        """A CHARACTER array actual must stay an array ABI argument, never scalar .data()."""
        arg, cpp = _compile_call_case(tmp_path, "char_array")
        assert isinstance(arg.actual_type, IntrinsicTypeExpr)
        assert arg.actual_type.category is IntrinsicCategory.CHARACTER
        assert arg.actual_rank == 1
        assert arg.actual_is_char_array is True
        assert arg.hidden_char_len_needed is True
        assert arg.representation is PassingKind.BY_REFERENCE
        assert "f2c::abi_call(F2C_ABI_PROC(ext_sub), char_array)" in cpp
        assert "char_array.data()" not in cpp

    def test_int_var_is_non_char_scalar(self, tmp_path: Path):
        arg, cpp = _compile_call_case(tmp_path, "int_var")
        assert isinstance(arg.actual_type, IntrinsicTypeExpr)
        assert arg.actual_type.category is IntrinsicCategory.INTEGER
        assert arg.actual_rank == 0
        assert arg.actual_is_char_array is False
        assert arg.hidden_char_len_needed is False
        assert "&int_var" in cpp

    def test_int_literal_is_non_char_scalar(self, tmp_path: Path):
        arg, cpp = _compile_call_case(tmp_path, "1")
        assert isinstance(arg.actual_type, IntrinsicTypeExpr)
        assert arg.actual_type.category is IntrinsicCategory.INTEGER
        assert arg.actual_rank == 0
        assert arg.actual_is_char_array is False
        assert arg.hidden_char_len_needed is False
        assert "f2c::abi_call(F2C_ABI_PROC(ext_sub), static_cast<f2c_i4>(1))" in cpp

    def test_char_array_element_is_scalar_char(self, tmp_path: Path):
        arg, _cpp = _compile_call_case(tmp_path, "char_array(1)")
        assert isinstance(arg.actual_type, IntrinsicTypeExpr)
        assert arg.actual_type.category is IntrinsicCategory.CHARACTER
        assert arg.actual_rank == 0
        assert arg.actual_is_char_array is False
        assert arg.hidden_char_len_needed is True
