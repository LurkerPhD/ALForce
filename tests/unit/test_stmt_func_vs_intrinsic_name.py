"""A name is a procedure, not a variable, when THIS unit defines it as one (Path A)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

from src.hir.bound_program import BoundProgram
from src.hir.semantic_plans import StatementFunctionPlan, StatementFunctionTarget
from src.intrinsics import INTRINSIC_NAMES
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _convert(tmp_path: Path, code: str) -> tuple[PassContext, str]:
    src = tmp_path / "sf_intr.f"
    src.write_text(code, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": "sf_intr", "path": str(src), "flags": {}},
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
    return ctx, ctx._emitted[str(src)]["cpp"]


def test_and_and_or_are_in_the_intrinsic_table() -> None:
    """Pins the collision: AND, OR, and PRESENT all live in ``INTRINSIC_NAMES``."""
    assert "AND" in INTRINSIC_NAMES and "OR" in INTRINSIC_NAMES
    assert "PRESENT" in INTRINSIC_NAMES


def test_bound_program_records_statement_function_plans() -> None:
    """Path A records statement functions as ``StatementFunctionPlan`` / ``StatementFunctionTarget``."""
    sf_fields = {f.name for f in dataclasses.fields(StatementFunctionPlan)}
    assert {"entity", "dummy_entities", "dummy_types", "return_type"} <= sf_fields
    assert hasattr(StatementFunctionTarget, "plan_id")
    assert hasattr(BoundProgram, "stmt_func_plan_for_node")
    assert hasattr(BoundProgram, "stmt_func_plans_for_scope")


def test_stmt_func_named_like_intrinsic_mints_no_shadowing_var(tmp_path: Path) -> None:
    """Statement functions ``AND(I,J)`` and ``OR(I,J)`` do not mint shadowing variables."""
    ctx, cpp = _convert(
        tmp_path,
        "      SUBROUTINE XFLDEF(I, J, K)\n"
        "      INTEGER I, J, K\n"
        "      INTEGER AND, OR\n"
        "      AND(I, J) = I + J\n"
        "      OR(I, J) = I * J\n"
        "      K = AND(1, 2) + OR(3, 4)\n"
        "      END\n",
    )
    bp = ctx.bound_program
    assert bp is not None
    sf_names = {
        bp.names_for(plan.entity)[0].emitted_name
        for _pid, plan in bp.operations
        if isinstance(plan, StatementFunctionPlan)
    }
    assert sf_names == {"and_", "or_"} or sf_names == {"and", "or"}
    assert "f2c_i4 and_" not in cpp and "f2c_i4 or_" not in cpp
    assert "auto and_ = [&]" in cpp or "auto and = [&]" in cpp


def test_intrinsic_present_mints_no_shadowing_var(tmp_path: Path) -> None:
    """Calling intrinsic ``PRESENT(X)`` does not mint a ``present_`` variable."""
    _ctx, cpp = _convert(
        tmp_path,
        "      SUBROUTINE CHECK(X)\n"
        "      INTEGER, OPTIONAL :: X\n"
        "      IF (PRESENT(X)) PRINT *, X\n"
        "      END\n",
    )
    assert "f2c_r4 present_" not in cpp
    assert "f2c_i4 present_" not in cpp
    assert "present_(" in cpp
