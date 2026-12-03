"""Unit tests for statement-function symbolization in Path A."""

from __future__ import annotations

from pathlib import Path

from src.hir.semantic_plans import StatementFunctionPlan
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _run_code(tmp_path: Path, code: str) -> tuple[PassContext, Path]:
    src = tmp_path / "sf.f90"
    src.write_text(code, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": "sf", "path": str(src), "flags": {}},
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
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    return ctx, src


class TestStmtFuncSymbolization:
    def test_name_marked_as_stmt_func(self, tmp_path: Path) -> None:
        ctx, src = _run_code(
            tmp_path,
            "program p\n"
            "  integer :: f, x\n"
            "  f(x) = 1\n"
            "  print *, f(2)\n"
            "end program p\n",
        )
        bp = ctx.bound_program
        assert bp is not None
        sf_plans = [
            plan for _pid, plan in bp.operations
            if isinstance(plan, StatementFunctionPlan)
        ]
        assert len(sf_plans) == 1
        assert bp.names_for(sf_plans[0].entity)[0].emitted_name == "f"
        assert "auto f = [&]" in ctx._emitted[str(src)]["cpp"]

    def test_dummy_params_recorded(self, tmp_path: Path) -> None:
        ctx, _ = _run_code(
            tmp_path,
            "program p\n"
            "  integer :: f, x, y\n"
            "  f(x, y) = x + y\n"
            "  print *, f(1, 2)\n"
            "end program p\n",
        )
        bp = ctx.bound_program
        assert bp is not None
        sf_plans = [
            plan for _pid, plan in bp.operations
            if isinstance(plan, StatementFunctionPlan)
        ]
        assert len(sf_plans) == 1
        assert len(sf_plans[0].dummy_entities) == 2
        assert len(sf_plans[0].dummy_types) == 2

    def test_array_target_not_marked(self, tmp_path: Path) -> None:
        ctx, _ = _run_code(
            tmp_path,
            "program p\n"
            "  integer :: a(3), i\n"
            "  i = 1\n"
            "  a(i) = 1\n"
            "end program p\n",
        )
        bp = ctx.bound_program
        assert bp is not None
        sf_plans = [
            plan for _pid, plan in bp.operations
            if isinstance(plan, StatementFunctionPlan)
        ]
        assert sf_plans == []
